"""PostgreSQL row-level security: the database itself keeps tenants apart.

Skipped on SQLite. CI runs this file against PostgreSQL 16.

The test database user is usually a superuser, and superusers skip RLS, so
these tests switch to an ordinary role with ``SET ROLE`` first, exactly the
kind of role the app should use in production.
"""

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction

from projects.models import Project
from tenancy.checks import check_row_level_security, tenant_scoped_tables
from tenancy.context import activate, deactivate, tenant_context

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(connection.vendor != "postgresql", reason="PostgreSQL only"),
]

PROBE_ROLE = "tenantkit_rls_probe"


@pytest.fixture
def app_role(db):
    """Run the rest of the test as a non-superuser (rolled back with the test)."""
    with connection.cursor() as cursor:
        cursor.execute(f"CREATE ROLE {PROBE_ROLE} NOLOGIN")
        cursor.execute(f"GRANT USAGE ON SCHEMA public TO {PROBE_ROLE}")
        cursor.execute(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {PROBE_ROLE}"
        )
        cursor.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {PROBE_ROLE}")
        cursor.execute(f"SET ROLE {PROBE_ROLE}")
    yield
    with connection.cursor() as cursor:
        cursor.execute("RESET ROLE")


@pytest.fixture
def rows(acme, globex):
    with tenant_context(acme):
        Project.objects.create(name="acme-1")
        Project.objects.create(name="acme-2")
    with tenant_context(globex):
        Project.objects.create(name="globex-1")


def raw_names() -> list[str]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM projects_project ORDER BY name")
        return [row[0] for row in cursor.fetchall()]


@pytest.mark.usefixtures("app_role", "rows")
class TestPolicy:
    def test_raw_sql_only_sees_active_tenant(self, acme, globex):
        with tenant_context(acme):
            assert raw_names() == ["acme-1", "acme-2"]
        with tenant_context(globex):
            assert raw_names() == ["globex-1"]

    def test_all_tenants_manager_is_still_limited_inside_a_tenant(self, acme):
        # The ORM opt-out can't leak data while a request's tenant is active.
        with tenant_context(acme):
            assert Project.all_tenants.count() == 2

    def test_no_active_tenant_means_cross_tenant_code_works(self):
        assert raw_names() == ["acme-1", "acme-2", "globex-1"]
        assert Project.all_tenants.count() == 3

    def test_cannot_insert_a_row_for_another_tenant(self, acme, globex):
        with (
            tenant_context(acme),
            pytest.raises(DatabaseError, match="row-level security"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                "INSERT INTO projects_project "
                "(tenant_id, name, description, status, created_at, updated_at) "
                "VALUES (%s, 'smuggled', '', 'active', now(), now())",
                [globex.pk],
            )

    def test_cannot_move_a_row_to_another_tenant(self, acme, globex):
        with tenant_context(acme), pytest.raises(DatabaseError), transaction.atomic():
            Project.all_tenants.filter(name="acme-1").update(tenant=globex)
        assert Project.all_tenants.filter(tenant=acme).count() == 2

    def test_updates_cannot_reach_other_tenants(self, acme):
        with tenant_context(acme):
            assert Project.all_tenants.update(description="touched") == 2
        assert Project.all_tenants.filter(description="touched").count() == 2

    def test_setting_follows_tenant_switches(self, acme, globex):
        with tenant_context(acme):
            assert len(raw_names()) == 2
            with tenant_context(globex):
                assert raw_names() == ["globex-1"]
            assert len(raw_names()) == 2
        assert len(raw_names()) == 3

    def test_rollback_cannot_leave_a_stale_setting(self, acme):
        # The setting is first sent inside a savepoint that then rolls back, so the
        # database is back to "no tenant" while acme is still active. The next query
        # must re-send it, or it would see every tenant's rows.
        assert len(raw_names()) == 3
        token = None
        try:
            with transaction.atomic():  # SAVEPOINT is sent while no tenant is active
                token = activate(acme)
                assert len(raw_names()) == 2  # set_config() now runs inside the savepoint
                raise RuntimeError("roll back")
        except RuntimeError:
            pass
        try:
            # Same tenant still active, so a naive cache would skip set_config().
            assert raw_names() == ["acme-1", "acme-2"]
        finally:
            deactivate(token)

    def test_server_side_cursor_still_gets_the_setting(self, acme):
        # .iterator() uses a named (server-side) cursor on PostgreSQL. The setting
        # must still really be sent, not just DECLAREd inside that cursor.
        assert len(raw_names()) == 3
        # atomic() first, so the iterator is the first query after the switch.
        with transaction.atomic(), tenant_context(acme):
            names = [p.name for p in Project.all_tenants.order_by("name").iterator()]
            assert names == ["acme-1", "acme-2"]
            assert raw_names() == ["acme-1", "acme-2"]

    def test_invitee_sees_invitations_from_other_tenants(self, acme, globex, alice, bob):
        from django.contrib.auth import get_user_model

        from tenancy.members import invitations_for
        from tenancy.models import Invitation

        dave = get_user_model().objects.create_user("dave", password="x")
        with tenant_context(globex):
            Invitation.objects.create(identifier="dave", invitee=dave, invited_by=bob)
        # The "my invitations" view runs with no tenant active, so RLS steps aside...
        assert invitations_for(dave).count() == 1
        # ...which matters: with another tenant active, the database hides it.
        with tenant_context(acme):
            assert invitations_for(dave).count() == 0

    def test_setting_survives_a_rolled_back_savepoint(self, acme, globex):
        # set_config() inside a savepoint is undone by its rollback; the backend
        # must notice and send the setting again.
        with tenant_context(acme):
            assert len(raw_names()) == 2
            try:
                with transaction.atomic(), tenant_context(globex):
                    assert raw_names() == ["globex-1"]
                    raise RuntimeError("roll back")
            except RuntimeError:
                pass
            assert raw_names() == ["acme-1", "acme-2"]
        assert len(raw_names()) == 3


def test_failed_setting_raises_a_django_error_and_marks_the_connection(acme):
    import psycopg
    from django.db import OperationalError

    connection.ensure_connection()
    connection._rls_tenant_id = "stale"  # force a set_config on the next query

    class DeadConnection:
        def __init__(self, real):
            self.real = real

        def __getattr__(self, name):
            return getattr(self.real, name)

        def execute(self, *args, **kwargs):
            raise psycopg.OperationalError("server closed the connection unexpectedly")

    # Swapped and put back here rather than with monkeypatch: the test database
    # teardown must find the real connection, whatever order fixtures end in.
    real = connection.connection
    connection.connection = DeadConnection(real)
    connection.errors_occurred = False
    try:
        with tenant_context(acme), pytest.raises(OperationalError):
            raw_names()
        # Django closes connections with errors_occurred at the end of the request.
        assert connection.errors_occurred is True
    finally:
        connection.connection = real
        connection.errors_occurred = False


class TestChecks:
    def test_every_tenant_scoped_table_has_rls(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT relname FROM pg_class WHERE relname = ANY(%s) AND relrowsecurity",
                [tenant_scoped_tables()],
            )
            protected = {row[0] for row in cursor.fetchall()}
        assert protected == set(tenant_scoped_tables())

    def test_superuser_connection_is_flagged(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            (is_super,) = cursor.fetchone()
        ids = [w.id for w in check_row_level_security(databases=["default"])]
        assert ("tenancy.E001" in ids) == is_super
        assert "tenancy.W002" not in ids

    @pytest.mark.usefixtures("app_role")
    def test_ordinary_role_passes(self):
        assert check_row_level_security(databases=["default"]) == []

    @pytest.mark.usefixtures("app_role")
    def test_check_command_passes_for_an_ordinary_role(self):
        call_command("check", "--database", "default")


@pytest.mark.usefixtures("app_role")
class TestLifecycleUnderThePolicy:
    """Deleting an account and purging tenants must reach rows in every tenant, even
    when started from a request scoped to one tenant."""

    def test_deleting_an_account_clears_links_in_other_tenants(self, alice, bob, acme, globex):
        from tenancy.lifecycle import delete_account

        with tenant_context(globex):
            project = Project.objects.create(name="Shared", owner=alice)
        with tenant_context(acme):
            assert delete_account(alice) == ["acme"]
        assert Project.all_tenants.get(pk=project.pk).owner_id is None

    def test_purging_removes_every_scoped_row(self, acme, globex):
        from datetime import timedelta

        from django.utils import timezone

        from tenancy.lifecycle import purge_closed_tenants
        from tenancy.models import Tenant

        with tenant_context(acme):
            Project.objects.create(name="Secret")
        Tenant.objects.filter(pk=acme.pk).update(
            is_active=False, closed_at=timezone.now() - timedelta(days=60)
        )
        with tenant_context(globex):
            assert purge_closed_tenants() == 1
        assert not Project.all_tenants.filter(tenant_id=acme.pk).exists()
