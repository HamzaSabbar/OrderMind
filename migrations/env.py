"""Online migrations only. The setup command owns the transaction and credentials."""

from alembic import context

connection = context.config.attributes["connection"]
context.configure(
    connection=connection,
    version_table_schema="workspace",
    include_schemas=True,
    include_name=lambda name, kind, parents: kind != "schema" or name == "workspace",
)
with context.begin_transaction():
    context.run_migrations()
