"""PostgreSQL backend that tells the database which tenant is active.

Before every query it makes sure the session setting ``app.tenant_id`` holds
the active tenant's id (or ``''`` when none is active). The row-level security
policies created by ``tenancy.rls`` read that setting, so inside a tenant the
database itself hides and refuses other tenants' rows, whatever the SQL says.

The setting is only sent when it changes. A rollback can undo a
``set_config()`` made inside the rolled-back transaction or savepoint, so the
cached value is forgotten on every rollback and on every new connection.
"""

from django.db.backends.postgresql import base
from psycopg import pq

from tenancy.context import get_current_tenant

SETTING = "app.tenant_id"
_UNKNOWN = object()


class DatabaseWrapper(base.DatabaseWrapper):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._rls_tenant_id = _UNKNOWN
        # Permanent wrapper: runs around every query on this connection.
        self.execute_wrappers.append(self._sync_tenant_setting)

    def _sync_tenant_setting(self, execute, sql, params, many, context):
        tenant = get_current_tenant()
        wanted = "" if tenant is None else str(tenant.pk)
        # In a failed transaction only ROLLBACK (TO SAVEPOINT) can run; the
        # setting is re-sent after it, because a rollback forgets the cache.
        failed = self.connection.info.transaction_status == pq.TransactionStatus.INERROR
        if wanted != self._rls_tenant_id and not failed:
            # The raw DB-API cursor: going through Django would re-enter this wrapper.
            context["cursor"].cursor.execute("SELECT set_config(%s, %s, false)", [SETTING, wanted])
            self._rls_tenant_id = wanted
        return execute(sql, params, many, context)

    def init_connection_state(self):
        self._rls_tenant_id = _UNKNOWN
        super().init_connection_state()

    def _rollback(self):
        super()._rollback()
        self._rls_tenant_id = _UNKNOWN

    def _savepoint_rollback(self, sid):
        super()._savepoint_rollback(sid)
        self._rls_tenant_id = _UNKNOWN
