"""One short-lived session per message. Only call() is available to an extractor."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.config import SNAPSHOT
from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.schemas import intake_tools as t
from app.schemas.intake_review import Claim, Fact, LookupReference, LookupResult, RunResult, Source
from app.schemas.request import ExistingCustomer, OrderRequest, ProspectReference
from app.services.buyers import resolve_buyer, resolve_factory_price
from app.services.evaluation import evaluate_request
from app.services.intake import IntakeError, site_evidence, with_saved_site
from app.services.intake_review import review
from app.services.validation import delivered_design
from app.workspace.database import workspace_transaction

Buyer = ExistingCustomer | ProspectReference
ARGUMENTS = {
    "search_buyers": t.Search,
    "read_buyer_context": t.Context,
    "resolve_design": t.Design,
    "read_price_basis": t.Price,
    "preview_confirmed_order": t.Preview,
}


class ToolDenied(ValueError):
    """Safe refusal. Storage and partner outages must propagate separately."""


class IntakeTools:
    def __init__(self, source: Source, received_at: datetime = SNAPSHOT):
        if received_at.utcoffset() is None or source.kind != "MESSAGE":
            raise ToolDenied("Provide the original message and a timezone-aware receipt time")
        self._source = source
        self._received = received_at.astimezone(UTC)
        self._cutoff = min(self._received, SNAPSHOT)
        self._buyer: Buyer | None = None
        self._key = None
        self._lookups: list[LookupResult] = []
        self._price_skus: dict[str, str] = {}
        self._confirmed: OrderRequest | None = None
        self._site_id = None
        self._site_revision = None

    def select_buyer(self, buyer: Buyer | None):
        """Trusted manager action, including clearing a selection or starting a prospect."""
        self._lookups.clear()
        self._price_skus.clear()
        self.invalidate_confirmation()
        self._buyer = None
        self._key = None
        if buyer is None:
            return
        if isinstance(buyer, ExistingCustomer):
            with read_snapshot() as connection:
                if FactoryRepository(connection).get_customer(buyer.customer_id) is None:
                    raise ToolDenied("Choose a valid buyer")
            self._key = buyer.customer_id
        elif isinstance(buyer, ProspectReference):
            if buyer.prospect_id:
                with workspace_transaction() as repo:
                    saved = repo.get_prospect(buyer.prospect_id)
                    if not saved or saved.company_name.strip() != buyer.company_name:
                        raise ToolDenied("Choose a valid prospect")
            self._key = str(buyer.prospect_id or uuid4())
        else:
            raise ToolDenied("Choose a valid buyer")
        self._buyer = buyer

    def invalidate_confirmation(self):
        self._confirmed = None
        self._site_id = None
        self._site_revision = None

    def confirm(self, request: OrderRequest, *, site_id: UUID | None = None):
        """Application only. Bind the exact immutable order to this selection and message."""
        self.invalidate_confirmation()
        self._require_buyer()
        if (
            not isinstance(request, OrderRequest)
            or request.customer != self._buyer
            or request.received_at != self._received
        ):
            raise ToolDenied("Confirm the current buyer and request")
        if site_id is not None:
            with workspace_transaction() as repo:
                site = repo.get_site(site_id)
                if not site:
                    raise ToolDenied("Site unavailable for selected buyer")
                try:
                    with_saved_site(request, site)
                except IntakeError:
                    raise ToolDenied("Site unavailable for selected buyer") from None
                self._site_id = site_id
                self._site_revision = site.revision
        self._confirmed = request

    def assess(self, claims: tuple[Claim, ...], *, corrections=(), year_context=None) -> RunResult:
        """Rebuild derived fields using only evidence from the current selection."""
        self.invalidate_confirmation()
        if any(edit.field == "customer_id" and edit.value != self._key for edit in corrections):
            self.select_buyer(None)
        records = tuple(self._lookups)
        if self._price_skus:
            # A verified rate for a different SKU must never follow a design change.
            design = review(
                self._source,
                tuple(c for c in claims if c.field == "product_id"),
                lookups=records,
                buyer_id=self._key,
                corrections=tuple(c for c in corrections if c.field == "product_id"),
            )
            sku = next((c.value for c in design.candidates if c.field == "product_id"), None)
            records = tuple(
                r
                for r in records
                if r.reference.call_id not in self._price_skus
                or self._price_skus[r.reference.call_id] == sku
            )
        return review(
            self._source,
            claims,
            lookups=records,
            buyer_id=self._key,
            corrections=corrections,
            year_context=year_context,
        )

    def _require_buyer(self):
        if self._buyer is None:
            raise ToolDenied("Ask the manager to select a buyer first")
        return self._buyer

    def call(self, name: str, arguments: dict) -> t.Reply:
        schema = ARGUMENTS.get(name) if type(name) is str else None
        if schema is None or type(arguments) is not dict:
            raise ToolDenied("Tool or arguments unavailable")
        try:
            args = schema.model_validate(arguments)
        except ValidationError:
            raise ToolDenied("Invalid tool arguments") from None
        call_id = uuid4().hex
        if isinstance(args, t.Search):
            return self._search(call_id, args.query)
        if isinstance(args, t.Preview):
            if self._confirmed is None:
                raise ToolDenied("Manager confirmation required")
            try:
                result = evaluate_request(
                    self._confirmed,
                    site_id=self._site_id,
                    expected_site_revision=self._site_revision,
                )
            except IntakeError:
                self.invalidate_confirmation()
                raise ToolDenied("Reconfirm the buyer and receiving site") from None
            return t.PreviewSummary(
                call_id=call_id,
                recommendation=result.recommendation,
                missing_fields=result.missing_fields,
                constraints=result.constraints,
                required_approvals=result.required_approvals,
            )
        with read_snapshot() as connection:
            factory = FactoryRepository(connection, as_of=self._cutoff)
            if isinstance(args, t.Context):
                result = self._context(factory, call_id, args.site_id)
            elif isinstance(args, t.Design):
                result = self._design(factory, call_id, args)
            elif isinstance(args, t.Price):
                result = self._price(factory, call_id, args.product_id)
            else:
                raise ToolDenied("Tool unavailable")
        self._record(result)
        return result

    @staticmethod
    def _search(call_id, query):
        with read_snapshot() as connection:
            customers = FactoryRepository(connection).search_customers(query, limit=5)
        with workspace_transaction() as repo:
            prospects = repo.search_prospects(query, limit=5)
        matches = [t.Match(kind="EXISTING", buyer_id=c.customer_id, name=c.name) for c in customers]
        matches.extend(
            t.Match(kind="PROSPECT", buyer_id=str(p.id), name=p.company_name) for p in prospects
        )
        return t.Matches(call_id=call_id, matches=tuple(matches))

    def _context(self, factory, call_id, site_id):
        buyer = self._require_buyer()
        profile = resolve_buyer(factory, buyer)
        if not profile:
            raise ToolDenied("Buyer unavailable")
        customer = profile.customer_id
        prospect = buyer.prospect_id if isinstance(buyer, ProspectReference) else None
        name = buyer.company_name if isinstance(buyer, ProspectReference) else profile.buyer.name
        history = tuple(
            t.Delivered(record_id=h.history_id, product_id=h.product_id, ordered=h.order_date)
            for h in profile.history
            if h.customer_id == customer and h.order_date <= self._cutoff.date()
        )
        sites = []
        registered = profile.registered_site
        if registered and registered.customer_id == customer:
            sites.append(
                t.Site(
                    record_id=registered.site_id, site_id=registered.site_id, city=registered.city
                )
            )
        if customer or prospect:
            with workspace_transaction() as repo:
                sites.extend(
                    t.Site(record_id=site_evidence(s), site_id=str(s.id), city=s.city)
                    for s in repo.list_sites(customer_id=customer, prospect_id=prospect)
                    if (s.customer_id, s.prospect_id) == (customer, prospect)
                )
        if site_id is not None:
            sites = [site for site in sites if site.site_id == site_id]
            if not sites:
                raise ToolDenied("Site unavailable for selected buyer")
        return t.BuyerContext(
            call_id=call_id,
            buyer=t.Match(kind=buyer.type, buyer_id=self._key, name=name),
            history=history[:5],
            sites=tuple(sites[:10]),
        )

    def _design(self, factory, call_id, args):
        sku = args.product_id
        delivered = None
        if args.mode in ("HISTORY", "PREVIOUS_ORDER"):
            buyer = self._require_buyer()
            if isinstance(buyer, ExistingCustomer):
                delivered = delivered_design(
                    factory.get_order_history(buyer.customer_id),
                    buyer.customer_id,
                    self._cutoff.date(),
                    args.history_id,
                )
                if delivered:
                    sku = delivered.product_id
        product = factory.get_product(sku) if sku else None
        if not product or product.product_id != sku:
            return t.ReviewNeeded(call_id=call_id, status="TECHNICAL_REVIEW_REQUIRED")
        return t.VerifiedDesign(
            call_id=call_id,
            record_id=delivered.history_id if delivered else sku,
            product_id=sku,
            name=product.name,
            status="DELIVERED" if delivered else "CATALOG",
        )

    def _price(self, factory, call_id, sku):
        profile = resolve_buyer(factory, self._require_buyer(), include_history=False)
        product = factory.get_product(sku)
        price = (
            resolve_factory_price(factory, profile, product)
            if profile and product and product.product_id == sku
            else None
        )
        if not price or price.currency != "MAD":
            return t.ReviewNeeded(call_id=call_id, status="PRICE_REVIEW_REQUIRED")
        key = f"RATE:{self._key}:{sku}" if price.source == "NEGOTIATED" else sku
        return t.FactoryBasis(
            call_id=call_id,
            record_id=key,
            product_id=sku,
            source=price.source,
            factory_unit_price=price.starting_price,
        )

    def _record(self, result):
        def store(key, **values):
            self._lookups.append(
                LookupResult(
                    reference=LookupReference(call_id=result.call_id, record_id=key),
                    buyer_id=self._key,
                    facts=tuple(Fact(field=k, value=v) for k, v in values.items()),
                )
            )

        if isinstance(result, t.BuyerContext):
            if result.buyer.kind == "EXISTING":
                store(self._key, customer_id=self._key, company_name=result.buyer.name)
            else:
                store(self._key, company_name=result.buyer.name)
            # History summaries are leads. Only resolve_design verifies the catalog match.
            for site in result.sites:
                store(site.record_id, destination=site.city)
        elif isinstance(result, t.VerifiedDesign):
            store(result.record_id, product_id=result.product_id, product_description=result.name)
        elif isinstance(result, t.FactoryBasis):
            self._price_skus[result.call_id] = result.product_id
            store(result.record_id, factory_unit_price=result.factory_unit_price)
