import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.catalog.models import ShadowClip

pytestmark = pytest.mark.django_db


def _clip(**over):
    base = dict(
        title="Moon speech", speaker="JFK", category=ShadowClip.Category.SPEECH,
        level=ShadowClip.Level.B1, youtube_id="abc123def45", start_sec=0, end_sec=20,
        transcript="We choose to go to the Moon.",
    )
    base.update(over)
    return ShadowClip.objects.create(**base)


def test_api_returns_active_clips_in_order(client):
    _clip(title="Second", order=1)
    _clip(title="First", youtube_id="xyz", order=0)
    data = client.get(reverse("webapp_shadowing")).json()
    assert [c["title"] for c in data["clips"]] == ["First", "Second"]
    clip = data["clips"][0]
    assert {"id", "title", "speaker", "category", "level", "youtube_id",
            "start_sec", "end_sec", "transcript"} <= set(clip)


def test_api_hides_inactive_clips(client):
    _clip(is_active=False)
    assert client.get(reverse("webapp_shadowing")).json()["clips"] == []


def test_api_is_public(client):
    resp = client.get(reverse("webapp_shadowing"))
    assert resp.status_code == 200  # no initData required — games tab is public


def test_seed_command_is_idempotent():
    call_command("seed_shadow_clips")
    first = ShadowClip.objects.count()
    assert first >= 5
    call_command("seed_shadow_clips")
    assert ShadowClip.objects.count() == first
