"""Test migrations and process restarts in a disposable, isolated project database."""

import subprocess
import sys
from contextlib import contextmanager
from uuid import UUID, uuid4

from scripts.workspace import ROOT, admin_engine, migrate, prepare_writer, verify_cluster


def probe(database, draft_id=None):
    from app.config import SNAPSHOT
    from app.workspace.database import workspace_transaction

    with workspace_transaction(database=database) as repo:
        if draft_id is None:
            buyer = repo.create_prospect("Isolated test buyer")
            site = repo.create_site("Agadir", prospect_id=buyer.id)
            draft = repo.create_draft({"quantity": 3000}, prospect_id=buyer.id, site_id=site.id)
            repo.save_evaluation(
                repo.load_inputs(draft.id),
                request_id=uuid4(),
                engine_version="test",
                factory_snapshot=SNAPSHOT,
                resolved_inputs={},
                result={"recommendation": "NEEDS_CLARIFICATION"},
            )
            print(draft.id)
        else:
            snapshot = repo.load_inputs(draft_id)
            (evaluation,) = repo.list_evaluations(draft_id)
            saved = repo.get_version(evaluation.version_id)
            if (
                snapshot.draft.payload != {"quantity": 3000}
                or snapshot.site.city != "Agadir"
                or snapshot.prospect.company_name != "Isolated test buyer"
                or snapshot != saved.input_snapshot
                or evaluation.result != {"recommendation": "NEEDS_CLARIFICATION"}
            ):
                raise RuntimeError("Stored workspace data changed across processes")


@contextmanager
def disposable_workspace():
    prepare_writer()
    name = "om_workspace_check_" + uuid4().hex
    with (
        admin_engine("postgres").connect().execution_options(isolation_level="AUTOCOMMIT") as admin
    ):
        verify_cluster(admin)
        admin.exec_driver_sql(f"CREATE DATABASE {name}")
        try:
            yield name, migrate(name)
        finally:
            # Only reached after this invocation created this random database.
            admin.exec_driver_sql(f"DROP DATABASE {name}")


def verify():
    with disposable_workspace() as (name, revision):
        command = [sys.executable, "-m", "scripts.check_workspace", name]
        key = UUID(subprocess.check_output(command, cwd=ROOT, text=True).strip())
        if migrate(name) != revision:
            raise RuntimeError("Reapplying the migration changed the revision")
        subprocess.run([*command, str(key)], cwd=ROOT, check=True)
        print(f"Passed isolated {revision} upgrade, re-upgrade and process restart")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        verify()
    else:
        prefix = "om_workspace_check_"
        if not sys.argv[1].startswith(prefix) or len(sys.argv[1]) != len(prefix) + 32:
            raise SystemExit("Expected a disposable workspace database")
        probe(sys.argv[1], UUID(sys.argv[2]) if len(sys.argv) == 3 else None)
