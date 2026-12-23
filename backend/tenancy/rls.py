"""PostgreSQL row-level security for tenant-scoped tables (defence in depth).

The ORM already fails closed: ``Model.objects`` refuses to run without an
active tenant and always filters by it. Row-level security adds a second
wall *in the database*, which also covers what the ORM can't see:

* raw SQL and ``.extra()``;
* ``Model.all_tenants`` used by mistake inside a request;
* inserts or updates that would move a row into another tenant.

Policy: while a tenant is active (``app.tenant_id`` is set by
``tenancy.db.postgresql``), only that tenant's rows are visible or writable.
With no tenant active (admin, migrations, maintenance tasks between tenants)
the policy steps aside, because that code has explicitly chosen to work
across tenants through ``all_tenants``.

PostgreSQL skips RLS for superusers and roles with BYPASSRLS, so the app
must connect as an ordinary role. The ``tenancy.E001`` system check fails
when it doesn't.

Add RLS to a new tenant-scoped table with a migration::

    from tenancy.rls import EnableRowLevelSecurity

    operations = [EnableRowLevelSecurity("billing_invoice")]
"""

from django.db import migrations

POLICY = "tenant_isolation"

_CURRENT = "NULLIF(current_setting('app.tenant_id', true), '')::bigint"

ENABLE_SQL = f"""
ALTER TABLE {{table}} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {{table}} FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS {POLICY} ON {{table}};
CREATE POLICY {POLICY} ON {{table}}
    USING ({_CURRENT} IS NULL OR tenant_id = {_CURRENT})
    WITH CHECK ({_CURRENT} IS NULL OR tenant_id = {_CURRENT});
"""

DISABLE_SQL = f"""
DROP POLICY IF EXISTS {POLICY} ON {{table}};
ALTER TABLE {{table}} NO FORCE ROW LEVEL SECURITY;
ALTER TABLE {{table}} DISABLE ROW LEVEL SECURITY;
"""


def _quote(schema_editor, table: str) -> str:
    return schema_editor.quote_name(table)


class EnableRowLevelSecurity(migrations.RunPython):
    """Migration operation: turn on the tenant policy for ``table``.

    A no-op on databases other than PostgreSQL, so SQLite development and
    tests keep working.
    """

    def __init__(self, table: str):
        self.table = table
        super().__init__(self._enable, self._disable, elidable=False)

    def _run(self, schema_editor, sql: str) -> None:
        if schema_editor.connection.vendor != "postgresql":
            return
        script = sql.format(table=_quote(schema_editor, self.table))
        for statement in filter(None, (part.strip() for part in script.split(";"))):
            schema_editor.execute(statement)

    def _enable(self, apps, schema_editor):
        self._run(schema_editor, ENABLE_SQL)

    def _disable(self, apps, schema_editor):
        self._run(schema_editor, DISABLE_SQL)

    def describe(self) -> str:
        return f"Enable tenant row-level security on {self.table}"

    def deconstruct(self):
        return (self.__class__.__name__, [self.table], {})
