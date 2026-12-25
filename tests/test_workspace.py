"""Live repository tests. No test records are committed in the application database."""

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.config import SNAPSHOT
from app.database import read_snapshot
from app.workspace.database import WorkspaceError, workspace_engine, workspace_transaction
from app.workspace.repository import WorkspaceConflict, WorkspaceRepository


@pytest.fixture
def repo():
    with workspace_engine().connect() as db:
        transaction = db.begin()
        try:
            yield WorkspaceRepository(db)
        finally:
            transaction.rollback()


def evaluation_fields():
    return {
        "request_id": uuid4(),
        "engine_version": "test-0.1.1",
        "factory_snapshot": SNAPSHOT,
        "resolved_inputs": {"product": "BOX005", "unit_price": Decimal("3.99")},
        "result": {
            "recommendation": "REVIEW",
            "margin_ratio": Decimal("32.58"),
            "evidence_ids": ["BOX005-A", "TQ0007"],
        },
    }


def test_separate_roles(repo):
    with read_snapshot() as reader:
        assert not reader.exec_driver_sql(
            "SELECT has_schema_privilege('workspace','USAGE')"
        ).scalar_one()
    assert repo.db.exec_driver_sql("SELECT current_user").scalar_one() == "om_workspace"
    assert not repo.db.exec_driver_sql(
        "SELECT has_schema_privilege('workspace','CREATE')"
    ).scalar_one()
    assert not repo.db.exec_driver_sql(
        "SELECT has_schema_privilege('ordermind','USAGE')"
    ).scalar_one()
    assert not repo.db.exec_driver_sql("""
        SELECT EXISTS (
            SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE c.relkind IN ('r','p','v','m') AND
                (n.nspname='ordermind' OR (n.nspname='workspace' AND c.relname='alembic_version'))
                AND (has_any_column_privilege(c.oid,'SELECT, INSERT, UPDATE, REFERENCES')
                    OR has_table_privilege(c.oid,'DELETE, TRUNCATE, TRIGGER'))
        )
    """).scalar_one()
    with pytest.raises(ProgrammingError), repo.db.begin_nested():
        repo.db.exec_driver_sql("SELECT * FROM ordermind.pending_orders LIMIT 0")


def test_draft_edit_and_conflict(repo):
    draft = repo.create_draft({})
    assert repo.get_draft(draft.id) == draft and draft in repo.list_drafts()
    assert repo.get_draft(uuid4()) is None
    site = repo.create_site("Agadir", customer_id="C007")
    assert site in repo.list_sites(customer_id="C007")
    edited = repo.update_draft(
        draft.id,
        draft.revision,
        customer_id="C007",
        site_id=site.id,
        payload={"max_unit_price": Decimal("5.20"), "shipping_included": False},
    )
    assert edited.revision == 2 and edited.payload == {
        "max_unit_price": "5.20",
        "shipping_included": False,
    }
    with pytest.raises(WorkspaceConflict):
        repo.update_draft(draft.id, draft.revision, payload={})
    with pytest.raises(ValueError):
        repo.update_draft(draft.id, edited.revision, created_at=SNAPSHOT)
    assert repo.get_draft(draft.id) == edited


def test_invalid_ownership_rolls_back(repo):
    buyer = repo.create_prospect("First buyer")
    other = repo.create_prospect("Second buyer")
    site = repo.create_site("Fez", prospect_id=buyer.id)
    assert site in repo.list_sites(prospect_id=buyer.id)
    assert repo.list_sites(prospect_id=other.id) == []
    for owner in (
        {},
        {"customer_id": "C007"},
        {"prospect_id": other.id},
        {"prospect_id": buyer.id, "customer_id": "C007"},
    ):
        with pytest.raises(IntegrityError), repo.db.begin_nested():
            repo.create_draft({}, site_id=site.id, **owner)
    with pytest.raises(IntegrityError), repo.db.begin_nested():
        repo.create_site("Fez")
    with pytest.raises(IntegrityError), repo.db.begin_nested():
        repo.create_draft(
            {}, customer_id="C007", site_id=repo.create_site("Fez", customer_id="C009").id
        )


def test_version_preserves_inputs_and_evidence(repo):
    buyer = repo.create_prospect("Atlas")
    site = repo.create_site("Agadir", prospect_id=buyer.id)
    draft = repo.create_draft({"quantity": 3000}, prospect_id=buyer.id, site_id=site.id)
    inputs = repo.load_inputs(draft.id)
    args = evaluation_fields()
    saved = repo.save_evaluation(inputs, **args)
    repo.update_prospect(buyer.id, 1, company_name="Revised")
    repo.update_site(site.id, 1, conditions={"notice_hours": 24})
    repo.update_draft(draft.id, 1, payload={"quantity": 4000})
    assert repo.get_prospect(buyer.id).company_name == "Revised"
    assert repo.get_site(site.id).revision == 2
    assert repo.get_prospect(buyer.id) in repo.list_prospects()
    assert repo.save_evaluation(inputs, **args) == saved
    assert repo.list_evaluations(draft.id) == [saved]
    assert saved in repo.list_evaluations()
    assert repo.get_evaluation(saved.id).result["margin_ratio"] == "32.58"
    version = repo.get_version(saved.version_id)
    assert version.input_snapshot == inputs
    assert version.draft_revision == 1
    assert version.input_snapshot.site.conditions == {}
    assert version.resolved_inputs["unit_price"] == "3.99"
    assert saved.factory_snapshot == SNAPSHOT
    with pytest.raises(WorkspaceConflict):
        repo.save_evaluation(inputs, **{**args, "result": {"recommendation": "ACCEPT"}})


@pytest.mark.parametrize("field", ["prospect", "site", "draft"])
def test_stale_inputs_block_save(repo, field):
    buyer = repo.create_prospect("Company")
    site = repo.create_site("Fez", prospect_id=buyer.id)
    draft = repo.create_draft({}, prospect_id=buyer.id, site_id=site.id)
    snapshot = repo.load_inputs(draft.id)
    if field == "prospect":
        repo.update_prospect(buyer.id, 1, email="someone@example.com")
    elif field == "site":
        repo.update_site(site.id, 1, city="Agadir")
    else:
        repo.update_draft(draft.id, 1, payload={"quantity": 500})
    with pytest.raises(WorkspaceConflict):
        repo.save_evaluation(snapshot, **evaluation_fields())
    assert not repo.list_evaluations(draft.id)


def test_scenario_save_and_atomic_failure(repo):
    draft = repo.create_draft({"quantity": 3000}, source_order_id="CMD007")
    original = repo.save_evaluation(repo.load_inputs(draft.id), **evaluation_fields())
    repo.update_draft(draft.id, 1, payload={"quantity": 4000})
    inputs = repo.load_inputs(draft.id)
    args = evaluation_fields()
    with pytest.raises(IntegrityError):
        repo.save_evaluation(
            inputs, **args, parent_evaluation_id=uuid4(), changes={"quantity": 4000}
        )
    assert repo.list_evaluations(draft.id) == [original]
    assert (
        repo.db.exec_driver_sql(
            "SELECT count(*) FROM workspace.order_versions WHERE draft_id=%s", (draft.id,)
        ).scalar_one()
        == 1
    )
    args.update(parent_evaluation_id=original.id, changes={"quantity": 4000})
    child = repo.save_evaluation(inputs, **args)
    assert repo.save_evaluation(inputs, **args) == child
    assert child.version_id != original.version_id
    (scenario,) = repo.list_scenarios(original.id)
    assert scenario.evaluation_id == child.id and scenario.changes == {"quantity": 4000}
    assert repo.get_version(original.version_id).input_snapshot.draft.payload == {"quantity": 3000}


@pytest.mark.parametrize("table", ["order_versions", "evaluations", "scenarios"])
def test_history_is_append_only(repo, table):
    for sql in [
        f"UPDATE workspace.{table} SET created_at=now() WHERE false",
        f"DELETE FROM workspace.{table} WHERE false",
    ]:
        with pytest.raises(ProgrammingError) as error, repo.db.begin_nested():
            repo.db.exec_driver_sql(sql)
        assert error.value.orig.sqlstate == "42501"


def test_failed_transaction_does_not_persist():
    with pytest.raises(WorkspaceError), workspace_transaction() as repo:
        draft = repo.create_draft({})
        repo.create_prospect(" ")
    with workspace_transaction() as repo:
        assert repo.get_draft(draft.id) is None
