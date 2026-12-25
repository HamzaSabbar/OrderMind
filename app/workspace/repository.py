"""Persistence only. The caller owns a short workspace transaction."""

from datetime import datetime
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic_core import to_jsonable_python
from sqlalchemy import Connection, text

from app.workspace.records import (
    Document,
    Draft,
    DraftSnapshot,
    Evaluation,
    OrderVersion,
    Prospect,
    ReceivingSite,
    Scenario,
)


class WorkspaceConflict(Exception):
    """An input changed or a retry reused an ID for a different operation."""


# SQL identifiers come exclusively from these internal mappings.
TABLES = {
    Prospect: "prospects",
    ReceivingSite: "receiving_sites",
    Draft: "order_drafts",
    OrderVersion: "order_versions",
    Evaluation: "evaluations",
    Scenario: "scenarios",
}
EDITABLE = {
    Prospect: {"company_name", "contact_name", "email", "phone"},
    ReceivingSite: {"city", "conditions"},
    Draft: {"customer_id", "prospect_id", "site_id", "payload"},
}


def _bind(values):
    return {
        k: Jsonb(to_jsonable_python(v)) if isinstance(v, dict) else v for k, v in values.items()
    }


class WorkspaceRepository:
    def __init__(self, connection: Connection):
        self.db = connection

    def _one(self, model, query, **params):
        row = self.db.execute(text(query), _bind(params)).mappings().one_or_none()
        return model.model_validate(row) if row is not None else None

    def _get(self, model, key, lock=False):
        suffix = " FOR SHARE" if lock else ""
        return self._one(
            model, f"SELECT * FROM workspace.{TABLES[model]} WHERE id=:id{suffix}", id=key
        )

    def _insert(self, model, **values):
        columns = ", ".join(values)
        params = ", ".join(":" + k for k in values)
        return self._one(
            model,
            f"INSERT INTO workspace.{TABLES[model]} ({columns}) VALUES ({params}) RETURNING *",
            **values,
        )

    def _update(self, model, key, expected_revision, changes):
        if not changes or changes.keys() - EDITABLE[model]:
            raise ValueError("Expected editable fields only")
        assignments = ", ".join(f"{k}=:{k}" for k in changes)
        row = self._one(
            model,
            f"""
            UPDATE workspace.{TABLES[model]} SET {assignments},
                revision=revision+1, updated_at=clock_timestamp()
            WHERE id=:id AND revision=:rev RETURNING *
        """,
            id=key,
            rev=expected_revision,
            **changes,
        )
        if row is None:
            raise WorkspaceConflict("Record missing or changed. Reload before editing.")
        return row

    def _list(self, model, query, **params):
        return [
            model.model_validate(row) for row in self.db.execute(text(query), params).mappings()
        ]

    def create_prospect(
        self, company_name: str, *, contact_name=None, email=None, phone=None
    ) -> Prospect:
        return self._insert(
            Prospect, company_name=company_name, contact_name=contact_name, email=email, phone=phone
        )

    def get_prospect(self, key: UUID) -> Prospect | None:
        return self._get(Prospect, key)

    def update_prospect(self, key: UUID, expected_revision: int, **changes) -> Prospect:
        return self._update(Prospect, key, expected_revision, changes)

    def list_prospects(self) -> list[Prospect]:
        return self._list(Prospect, "SELECT * FROM workspace.prospects ORDER BY company_name,id")

    def search_prospects(
        self, query: str = "", *, limit: int = 25, offset: int = 0
    ) -> list[Prospect]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid prospect page")
        return self._list(
            Prospect,
            """
            SELECT * FROM workspace.prospects
            WHERE strpos(lower(company_name), lower(:q)) > 0
               OR strpos(lower(contact_name), lower(:q)) > 0
               OR strpos(lower(email), lower(:q)) > 0
               OR strpos(phone, :q) > 0
            ORDER BY company_name, id LIMIT :limit OFFSET :offset
            """,
            q=query.strip(),
            limit=limit,
            offset=offset,
        )

    def create_site(
        self, city: str, *, customer_id=None, prospect_id=None, conditions=None
    ) -> ReceivingSite:
        return self._insert(
            ReceivingSite,
            city=city,
            customer_id=customer_id,
            prospect_id=prospect_id,
            conditions={} if conditions is None else conditions,
        )

    def get_site(self, key: UUID) -> ReceivingSite | None:
        return self._get(ReceivingSite, key)

    def update_site(self, key: UUID, expected_revision: int, **changes) -> ReceivingSite:
        return self._update(ReceivingSite, key, expected_revision, changes)

    def list_sites(self, *, customer_id=None, prospect_id=None) -> list[ReceivingSite]:
        if (customer_id is None) == (prospect_id is None):
            raise ValueError("Specify exactly one buyer")
        return self._list(
            ReceivingSite,
            """
            SELECT * FROM workspace.receiving_sites
            WHERE customer_id=:customer OR prospect_id=:prospect ORDER BY city,id
        """,
            customer=customer_id,
            prospect=prospect_id,
        )

    def create_draft(
        self,
        payload: Document,
        *,
        customer_id=None,
        prospect_id=None,
        site_id=None,
        source_order_id=None,
    ) -> Draft:
        return self._insert(
            Draft,
            payload=payload,
            customer_id=customer_id,
            prospect_id=prospect_id,
            site_id=site_id,
            source_order_id=source_order_id,
        )

    def get_draft(self, key: UUID) -> Draft | None:
        return self._get(Draft, key)

    def update_draft(self, key: UUID, expected_revision: int, **changes) -> Draft:
        """Replace supplied fields, including the entire payload when present."""
        return self._update(Draft, key, expected_revision, changes)

    def list_drafts(self, *, limit=None, offset=0) -> list[Draft]:
        return self._list(
            Draft,
            "SELECT * FROM workspace.order_drafts ORDER BY updated_at DESC,id LIMIT :limit OFFSET :offset",
            limit=limit,
            offset=offset,
        )

    def load_inputs(self, draft_id: UUID) -> DraftSnapshot:
        """Read consistent inputs. End this transaction before evaluating quotes."""
        draft = self._get(Draft, draft_id, lock=True)
        if draft is None:
            raise WorkspaceConflict("Draft no longer available")
        return DraftSnapshot(
            draft=draft,
            prospect=self._get(Prospect, draft.prospect_id, lock=True)
            if draft.prospect_id
            else None,
            site=self._get(ReceivingSite, draft.site_id, lock=True) if draft.site_id else None,
        )

    def get_version(self, key: UUID) -> OrderVersion | None:
        return self._get(OrderVersion, key)

    def list_versions(self, draft_id: UUID, *, limit=25, offset=0) -> list[OrderVersion]:
        return self._list(
            OrderVersion,
            """
            SELECT * FROM workspace.order_versions WHERE draft_id=:id
            ORDER BY created_at DESC,id LIMIT :limit OFFSET :offset
        """,
            id=draft_id,
            limit=limit,
            offset=offset,
        )

    def get_evaluation(self, key: UUID) -> Evaluation | None:
        return self._get(Evaluation, key)

    def by_request(self, request_id: UUID) -> Evaluation | None:
        return self._one(
            Evaluation, "SELECT * FROM workspace.evaluations WHERE request_id=:key", key=request_id
        )

    def scenario_for(self, evaluation_id: UUID) -> Scenario | None:
        return self._one(
            Scenario,
            "SELECT * FROM workspace.scenarios WHERE evaluation_id=:key",
            key=evaluation_id,
        )

    def list_evaluations(
        self, draft_id: UUID | None = None, *, limit=None, offset=0
    ) -> list[Evaluation]:
        return self._list(
            Evaluation,
            """
            SELECT e.* FROM workspace.evaluations e JOIN workspace.order_versions v ON v.id=e.version_id
            WHERE CAST(:draft AS uuid) IS NULL OR v.draft_id=:draft ORDER BY e.created_at DESC,e.id
            LIMIT :limit OFFSET :offset
        """,
            draft=draft_id,
            limit=limit,
            offset=offset,
        )

    def list_scenarios(self, parent_id: UUID) -> list[Scenario]:
        return self._list(
            Scenario,
            """
            SELECT * FROM workspace.scenarios WHERE parent_evaluation_id=:parent ORDER BY created_at,id
        """,
            parent=parent_id,
        )

    def comparison_choices(self):
        """Small labels only. Fetch detailed decisions on selection."""
        return (
            self.db.execute(
                text("""
            SELECT e.id, e.created_at, v.draft_revision, v.draft_id,
                   e.result->>'product_id' AS product, e.result->>'quantity' AS quantity,
                   COALESCE(v.resolved_inputs #>> '{request,customer,company_name}',
                            v.resolved_inputs #>> '{request,customer,customer_id}') AS buyer,
                   s.parent_evaluation_id AS parent
            FROM workspace.evaluations e
            JOIN workspace.order_versions v ON v.id=e.version_id
            LEFT JOIN workspace.scenarios s ON s.evaluation_id=e.id
            ORDER BY e.created_at DESC, e.id
        """)
            )
            .mappings()
            .all()
        )

    def save_evaluation(
        self,
        inputs: DraftSnapshot,
        *,
        resolved_inputs: Document,
        result: Document,
        request_id: UUID,
        engine_version: str,
        factory_snapshot: datetime,
        parent_evaluation_id: UUID | None = None,
        changes: Document | None = None,
        branch_from_version: bool = False,
    ) -> Evaluation:
        """Save version, result and optional scenario as one unit, even on retry."""
        if factory_snapshot.utcoffset() is None:
            raise ValueError("Factory time must include a timezone")
        if (parent_evaluation_id is None) != (changes is None) or changes == {}:
            raise ValueError("A scenario needs a parent and nonempty changes")
        with self.db.begin_nested():
            # Serialize simultaneous retries before looking up the unique request key.
            self.db.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": str(request_id)},
            )
            prior = self.by_request(request_id)
            if prior:
                version = self.get_version(prior.version_id)
                link = self.scenario_for(prior.id)
                if (
                    version.input_snapshot != inputs
                    or version.resolved_inputs != to_jsonable_python(resolved_inputs)
                    or prior.result != to_jsonable_python(result)
                    or prior.engine_version != engine_version
                    or prior.factory_snapshot != factory_snapshot
                    or (link.parent_evaluation_id if link else None) != parent_evaluation_id
                    or (link.changes if link else None) != to_jsonable_python(changes)
                ):
                    raise WorkspaceConflict("Request ID already used with different data")
                return prior
            if branch_from_version:
                parent = self.get_evaluation(parent_evaluation_id) if parent_evaluation_id else None
                if not parent:
                    raise WorkspaceConflict("Missing scenario parent")
                base = self.get_version(parent.version_id).input_snapshot
                unchanged = inputs.draft.model_copy(update={"payload": base.draft.payload})
                if inputs.model_copy(update={"draft": unchanged}) != base:
                    raise WorkspaceConflict("Scenario must retain the parent draft, buyer and site")
            elif self.load_inputs(inputs.draft.id) != inputs:
                raise WorkspaceConflict(
                    "Draft, prospect or receiving site changed during evaluation"
                )
            version = self._insert(
                OrderVersion,
                draft_id=inputs.draft.id,
                draft_revision=inputs.draft.revision,
                input_snapshot=inputs.model_dump(mode="json"),
                resolved_inputs=resolved_inputs,
            )
            evaluation = self._insert(
                Evaluation,
                version_id=version.id,
                request_id=request_id,
                engine_version=engine_version,
                factory_snapshot=factory_snapshot,
                result=result,
            )
            if parent_evaluation_id is not None:
                self._insert(
                    Scenario,
                    parent_evaluation_id=parent_evaluation_id,
                    evaluation_id=evaluation.id,
                    changes=changes,
                )
            return evaluation
