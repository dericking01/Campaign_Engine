from datetime import date

from app.api.routers import intelligence as ir
from app.services import intelligence_service as svc


def test_cache_key_depends_on_endpoint_arguments_and_filters():
    f = svc.Filters(from_=date(2026, 12, 1), to=date(2026, 12, 30))
    same = svc.Filters(from_=date(2026, 12, 1), to=date(2026, 12, 30))
    other = svc.Filters(from_=date(2026, 12, 1), to=date(2026, 12, 30), channel="SMS")
    k = ir._cache_key(svc.campaign_detail, (2, f))
    assert k == ir._cache_key(svc.campaign_detail, (2, same))
    assert k != ir._cache_key(svc.campaign_detail, (3, f))
    assert k != ir._cache_key(svc.campaign_detail, (2, other))
    assert k != ir._cache_key(svc.churn, (f,))
    assert k.startswith("campaign:intelligence:")
