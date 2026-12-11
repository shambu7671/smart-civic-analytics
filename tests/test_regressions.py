from pathlib import Path
from types import SimpleNamespace

from app import create_app
from app.routes.admin import find_active_assignment, same_active_assignment
from app.services import duplicate_service


ROOT = Path(__file__).resolve().parents[1]


def test_text_similarity_handles_inflection_and_spelling_variation():
    score = duplicate_service.text_similarity(
        "pothole near the college gates",
        "potholes by college gate",
    )
    assert score >= 0.25


def test_nearby_same_category_reports_remain_duplicate_candidates_with_weak_signals():
    assert duplicate_service.should_create_candidate(
        distance=50,
        category=1.0,
        image=0.05,
        text_score=0.25,
        score=0.43,
        threshold=0.45,
        radius=100,
    )


def test_far_reports_are_not_marked_only_because_categories_match():
    assert not duplicate_service.should_create_candidate(
        distance=80,
        category=1.0,
        image=0.0,
        text_score=0.0,
        score=0.26,
        threshold=0.45,
        radius=100,
    )


def test_duplicate_analysis_saves_a_low_score_nearby_candidate(monkeypatch):
    app = create_app({
        "TESTING": True,
        "SKIP_DB_INIT": True,
        "SECRET_KEY": "test-secret",
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "DUPLICATE_RADIUS_METERS": 100,
        "DUPLICATE_CANDIDATE_THRESHOLD": 0.45,
    })
    existing = SimpleNamespace(
        id=1,
        category_id=1,
        image_path="existing.png",
        description="road pothole by the college",
        translated_text=None,
    )
    report = SimpleNamespace(
        id=2,
        category_id=1,
        image_path="new.png",
        description="potholes near campus entrance",
        translated_text=None,
    )
    added = []

    class EmptyCandidateQuery:
        def filter(self, *args, **kwargs):
            return self

        def filter_by(self, **kwargs):
            return self

        def first(self):
            return None

    monkeypatch.setattr(duplicate_service, "location_candidates", lambda _: [existing])
    monkeypatch.setattr(duplicate_service, "distance_meters", lambda *_: 50.0)
    monkeypatch.setattr(duplicate_service, "perceptual_similarity", lambda *_: 0.05)
    monkeypatch.setattr(duplicate_service, "text_similarity", lambda *_: 0.25)
    monkeypatch.setattr(duplicate_service, "get_setting", lambda key, default, cast: cast(default))
    with app.app_context():
        # Flask-SQLAlchemy's scoped session and model query descriptors need
        # an active application context even when the database calls are
        # replaced by test doubles.
        monkeypatch.setattr(duplicate_service.DuplicateCandidate, "query", EmptyCandidateQuery())
        monkeypatch.setattr(duplicate_service.db.session, "add", added.append, raising=False)
        monkeypatch.setattr(duplicate_service.db.session, "commit", lambda: None, raising=False)
        candidates = duplicate_service.analyze_duplicates(report)

    assert len(candidates) == 1
    assert candidates[0].decision == "PENDING"
    assert added == candidates


def test_identical_open_assignment_is_detected_case_insensitively():
    assignment = SimpleNamespace(
        issue_id=7,
        assigned_to="Road Team",
        department="Public Works",
        completed_at=None,
    )

    assert same_active_assignment(assignment, 7, "road team", "PUBLIC WORKS")
    assert find_active_assignment([assignment], 7, "ROAD TEAM", "Public Works") is assignment


def test_completed_or_different_assignment_is_not_suppressed():
    completed = SimpleNamespace(
        issue_id=7,
        assigned_to="Road Team",
        department="Public Works",
        completed_at=object(),
    )
    assert not same_active_assignment(completed, 7, "Road Team", "Public Works")
    assert find_active_assignment([completed], 7, "Other Team", "Public Works") is None


def test_map_frontend_binds_filters_and_uses_pinned_heat_plugin():
    map_js = (ROOT / "static" / "js" / "map.js").read_text(encoding="utf-8")
    public_map_js = (ROOT / "static" / "js" / "public-map.js").read_text(encoding="utf-8")
    mirrored_map_js = (ROOT / "app" / "static" / "js" / "map.js").read_text(encoding="utf-8")
    mirrored_public_map_js = (ROOT / "app" / "static" / "js" / "public-map.js").read_text(encoding="utf-8")
    base_template = (ROOT / "app" / "templates" / "base.html").read_text(encoding="utf-8")

    assert "getElementById(`filter-${name}`)" in map_js
    assert "getElementById(`filter-${k==='start'" not in map_js
    assert "L.heatLayer" in map_js and "L.heatLayer" in public_map_js
    for source in (map_js, mirrored_map_js):
        assert "civicMapRequest" in source
        assert "getElementById(`filter-${name}`)" in source
    for source in (public_map_js, mirrored_public_map_js):
        assert "publicMapRequest" in source
        assert "typeof L.heatLayer" in source
    assert "leaflet.heat/0.2.0/leaflet-heat.js" in base_template


def test_duplicate_pair_is_canonical_and_rescan_is_exposed():
    service = (ROOT / "app" / "services" / "duplicate_service.py").read_text(encoding="utf-8")
    admin = (ROOT / "app" / "routes" / "admin.py").read_text(encoding="utf-8")
    assert "if existing.id >= report.id" in service
    assert "DuplicateCandidate.new_report_id == existing.id" in service
    assert "_python_location_candidates(report, radius)" in service
    assert '@admin_bp.post("/duplicates/recheck")' in admin
    assert "require_csrf()" in admin
