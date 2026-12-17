"""Authenticated scheduling boundary for tenant-scoped queue delivery."""
from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_maintenance_requires_a_scheduler_credential():
    from app.api.endpoints.cloudflare_dispatch_maintenance import router, maintenance_settings, MaintenanceSettings
    from app.services.cloudflare_dispatch import CloudflareQueueConfig

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[maintenance_settings] = lambda: MaintenanceSettings(
        token="x" * 32, queue=CloudflareQueueConfig("a" * 32, "b" * 32, "token", b"k" * 32, 600, 600))
    response = TestClient(app).post('/maintenance/cloudflare-dispatch')
    assert response.status_code == 401


def test_authenticated_maintenance_dispatches_a_bounded_batch(monkeypatch):
    import app.api.endpoints.cloudflare_dispatch_maintenance as endpoint
    from app.services.cloudflare_dispatch import CloudflareQueueConfig

    class FakeSession:
        def __enter__(self): return self
        def __exit__(self, *_args): return None
        def execute(self, _query): return None
        def scalar(self, _query): return 'trusted-org'

    app = FastAPI()
    app.include_router(endpoint.router)
    app.dependency_overrides[endpoint.maintenance_settings] = lambda: endpoint.MaintenanceSettings(
        token='x' * 32, queue=CloudflareQueueConfig('a' * 32, 'b' * 32, 'token', b'k' * 32, 600, 600))
    app.dependency_overrides[endpoint.maintenance_factory] = lambda: FakeSession
    calls = []
    monkeypatch.setattr(endpoint, 'dispatch_cloudflare_once', lambda _factory, org, _config, _client: calls.append(org) or True)
    response = TestClient(app).post('/maintenance/cloudflare-dispatch', headers={'Authorization': 'Bearer ' + 'x' * 32})
    assert response.status_code == 200
    assert response.json() == {'attempted': 5}
    assert calls == ['trusted-org'] * 5


def test_maintenance_starts_no_more_dispatches_after_time_budget(monkeypatch):
    import app.api.endpoints.cloudflare_dispatch_maintenance as endpoint
    from app.services.cloudflare_dispatch import CloudflareQueueConfig

    class FakeSession:
        def __enter__(self): return self
        def __exit__(self, *_args): return None
        def execute(self, _query): return None
        def scalar(self, _query): return 'trusted-org'

    app = FastAPI()
    app.include_router(endpoint.router)
    app.dependency_overrides[endpoint.maintenance_settings] = lambda: endpoint.MaintenanceSettings(
        token='x' * 32, queue=CloudflareQueueConfig('a' * 32, 'b' * 32, 'token', b'k' * 32, 600, 600))
    app.dependency_overrides[endpoint.maintenance_factory] = lambda: FakeSession
    clock = iter([0, 0, 16])
    monkeypatch.setattr(endpoint, 'monotonic', lambda: next(clock))
    calls = []
    monkeypatch.setattr(endpoint, 'dispatch_cloudflare_once', lambda _factory, org, _config, _client: calls.append(org) or True)
    response = TestClient(app).post('/maintenance/cloudflare-dispatch', headers={'Authorization': 'Bearer ' + 'x' * 32})
    assert response.status_code == 200
    assert response.json() == {'attempted': 1}
    assert calls == ['trusted-org']


def test_upload_dispatch_is_skipped_when_cloudflare_is_disabled(monkeypatch):
    import app.api.endpoints.cloudflare_dispatch_maintenance as endpoint
    from app.core.config import settings

    monkeypatch.setattr(settings, 'CLOUDFLARE_ENABLED', False)
    calls = []
    monkeypatch.setattr(endpoint, 'dispatch_cloudflare_once', lambda *args: calls.append(args))
    endpoint.dispatch_org_now('trusted-org')
    assert not calls


def test_upload_dispatch_sends_the_uploaders_organization(monkeypatch):
    import app.api.endpoints.cloudflare_dispatch_maintenance as endpoint
    from app.core.config import settings
    from app.services.cloudflare_dispatch import CloudflareQueueConfig

    config = CloudflareQueueConfig('a' * 32, 'b' * 32, 'token', b'k' * 32, 600, 600)
    monkeypatch.setattr(settings, 'CLOUDFLARE_ENABLED', True)
    monkeypatch.setattr(endpoint, 'queue_config', lambda: config)
    monkeypatch.setattr(endpoint, 'dispatch_factory', lambda: 'factory')
    calls = []
    monkeypatch.setattr(endpoint, 'dispatch_cloudflare_once',
                        lambda factory, org, cfg, _client: calls.append((factory, org, cfg)) or True)
    endpoint.dispatch_org_now('trusted-org')
    assert calls == [('factory', 'trusted-org', config)]


def test_upload_dispatch_failure_is_left_to_the_scheduled_sweep(monkeypatch):
    import app.api.endpoints.cloudflare_dispatch_maintenance as endpoint
    from app.core.config import settings

    monkeypatch.setattr(settings, 'CLOUDFLARE_ENABLED', True)

    def broken():
        raise RuntimeError('secret detail')

    warnings = []
    monkeypatch.setattr(endpoint, 'dispatch_factory', broken)
    monkeypatch.setattr(endpoint.logger, 'warning', lambda msg, *args: warnings.append(msg % args))
    endpoint.dispatch_org_now('trusted-org')
    assert len(warnings) == 1 and 'scheduled sweep' in warnings[0]
    assert 'secret detail' not in warnings[0]
