"""Create the six workspace tables and restrict access for the application."""

from alembic import op

revision = "0001_workspace"
down_revision = None

IDENTITY = """
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
"""
EDITABLE = f"""
    {IDENTITY},
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0)
"""


def upgrade():
    op.execute(f"""
        CREATE TABLE workspace.prospects (
            {EDITABLE},
            company_name text NOT NULL CHECK (btrim(company_name) <> ''),
            contact_name text,
            email text,
            phone text
        )
    """)
    op.execute(f"""
        CREATE TABLE workspace.receiving_sites (
            {EDITABLE},
            customer_id text CHECK (btrim(customer_id) <> ''),
            prospect_id uuid REFERENCES workspace.prospects,
            city text NOT NULL CHECK (btrim(city) <> ''),
            conditions jsonb NOT NULL CHECK (jsonb_typeof(conditions) = 'object'),
            CHECK (num_nonnulls(customer_id, prospect_id) = 1),
            UNIQUE (id, customer_id),
            UNIQUE (id, prospect_id)
        )
    """)
    # A draft may have no buyer yet. A chosen workspace site must belong
    # to the selected buyer. For a registered factory site use no override.
    op.execute(f"""
        CREATE TABLE workspace.order_drafts (
            {EDITABLE},
            customer_id text CHECK (btrim(customer_id) <> ''),
            prospect_id uuid REFERENCES workspace.prospects,
            site_id uuid,
            source_order_id text CHECK (btrim(source_order_id) <> ''),
            payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
            CHECK (num_nonnulls(customer_id, prospect_id) <= 1),
            CHECK (site_id IS NULL OR num_nonnulls(customer_id, prospect_id) = 1),
            FOREIGN KEY (site_id, customer_id) REFERENCES workspace.receiving_sites(id, customer_id),
            FOREIGN KEY (site_id, prospect_id) REFERENCES workspace.receiving_sites(id, prospect_id)
        )
    """)
    op.execute(f"""
        CREATE TABLE workspace.order_versions (
            {IDENTITY},
            draft_id uuid NOT NULL REFERENCES workspace.order_drafts,
            draft_revision integer NOT NULL CHECK (draft_revision > 0),
            input_snapshot jsonb NOT NULL CHECK (jsonb_typeof(input_snapshot) = 'object'),
            resolved_inputs jsonb NOT NULL CHECK (jsonb_typeof(resolved_inputs) = 'object')
        )
    """)
    op.execute(f"""
        CREATE TABLE workspace.evaluations (
            {IDENTITY},
            version_id uuid NOT NULL UNIQUE REFERENCES workspace.order_versions,
            request_id uuid NOT NULL UNIQUE,
            engine_version text NOT NULL CHECK (btrim(engine_version) <> ''),
            factory_snapshot timestamptz NOT NULL,
            result jsonb NOT NULL CHECK (jsonb_typeof(result) = 'object')
        )
    """)
    op.execute(f"""
        CREATE TABLE workspace.scenarios (
            {IDENTITY},
            parent_evaluation_id uuid NOT NULL REFERENCES workspace.evaluations,
            evaluation_id uuid NOT NULL UNIQUE REFERENCES workspace.evaluations,
            changes jsonb NOT NULL CHECK (jsonb_typeof(changes) = 'object' AND changes <> '{{}}'::jsonb),
            CHECK (parent_evaluation_id <> evaluation_id)
        )
    """)
    op.execute("CREATE INDEX ON workspace.order_drafts (updated_at DESC, id)")
    op.execute("CREATE INDEX ON workspace.order_versions (draft_id)")
    op.execute("CREATE INDEX ON workspace.evaluations (created_at DESC, id)")
    op.execute("CREATE INDEX ON workspace.scenarios (parent_evaluation_id)")
    op.execute("""
        GRANT SELECT, INSERT ON workspace.prospects, workspace.receiving_sites,
            workspace.order_drafts, workspace.order_versions, workspace.evaluations,
            workspace.scenarios TO om_workspace
    """)
    for table, columns in (
        ("prospects", "company_name, contact_name, email, phone"),
        ("receiving_sites", "city, conditions"),
        ("order_drafts", "customer_id, prospect_id, site_id, payload"),
    ):
        op.execute(
            f"GRANT UPDATE ({columns}, revision, updated_at) ON workspace.{table} TO om_workspace"
        )


def downgrade():
    raise RuntimeError("Workspace history is persistent. Restore a backup instead of dropping it.")
