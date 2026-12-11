from math import asin, cos, radians, sin, sqrt

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy import or_, text
from flask import current_app
from app import db
from app.models.report import Report
from app.models.duplicate import DuplicateCandidate
from app.services.image_service import perceptual_similarity
from app.services.setting_service import get_setting


def text_similarity(a, b):
    docs = [(a or "").strip(), (b or "").strip()]
    if not docs[0] or not docs[1]:
        return 0.0

    def cosine_score(vectorizer):
        try:
            matrix = vectorizer.fit_transform(docs)
        except ValueError:
            return 0.0
        return float(cosine_similarity(matrix[0:1], matrix[1:2])[0][0])

    word_score = cosine_score(TfidfVectorizer(
        stop_words="english", ngram_range=(1, 2), strip_accents="unicode"
    ))
    # Character n-grams retain useful overlap when citizens use inflections,
    # spelling variations, or slightly different word boundaries.
    char_score = cosine_score(TfidfVectorizer(
        analyzer="char_wb", ngram_range=(3, 5), strip_accents="unicode"
    ))
    return max(word_score, char_score)


def category_similarity(a, b):
    return 1.0 if a.category_id == b.category_id else 0.0


def _haversine_meters(lat1, lon1, lat2, lon2):
    earth_radius = 6371000.0
    d_lat = radians(lat2 - lat1)
    d_lon = radians(lon2 - lon1)
    a = sin(d_lat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(d_lon / 2) ** 2
    return earth_radius * 2 * asin(min(1.0, sqrt(a)))


def _python_location_candidates(report, radius):
    if report.latitude is None or report.longitude is None:
        return []
    nearby = []
    for existing in Report.query.filter(Report.id != report.id).all():
        if existing.latitude is None or existing.longitude is None:
            continue
        distance = _haversine_meters(report.latitude, report.longitude, existing.latitude, existing.longitude)
        if distance <= radius:
            nearby.append((distance, existing))
    nearby.sort(key=lambda item: item[0])
    return [existing for _, existing in nearby[:50]]


def location_candidates(report):
    radius = max(1.0, get_setting("DUPLICATE_RADIUS_METERS", current_app.config["DUPLICATE_RADIUS_METERS"], float))
    sql = text("""
        SELECT r.id
        FROM reports r
        WHERE r.id <> :rid
          AND ST_DWithin(r.location_geometry, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography, :radius)
        ORDER BY ST_Distance(r.location_geometry, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography)
        LIMIT 50
    """)
    try:
        ids = [row[0] for row in db.session.execute(sql, {"rid": report.id, "lon": report.longitude, "lat": report.latitude, "radius": radius})]
        # The coordinate fallback also covers legacy rows whose geography
        # value was never populated, while preserving the indexed query for
        # the normal case where nearby IDs are found.
        return Report.query.filter(Report.id.in_(ids)).all() if ids else _python_location_candidates(report, radius)
    except Exception as exc:
        # A legacy database may not have the geography column/index yet. Keep
        # duplicate detection working while the database is being upgraded.
        db.session.rollback()
        current_app.logger.warning("PostGIS nearby search failed; using coordinate fallback: %s", exc)
        return _python_location_candidates(report, radius)


def distance_meters(a, b):
    try:
        row = db.session.execute(text("""
            SELECT ST_Distance(
                ST_SetSRID(ST_MakePoint(:lon1, :lat1), 4326)::geography,
                ST_SetSRID(ST_MakePoint(:lon2, :lat2), 4326)::geography
            )
        """), {"lon1": a.longitude, "lat1": a.latitude, "lon2": b.longitude, "lat2": b.latitude}).scalar_one()
        return float(row)
    except Exception as exc:
        db.session.rollback()
        current_app.logger.warning("PostGIS distance calculation failed; using coordinate fallback: %s", exc)
        return _haversine_meters(a.latitude, a.longitude, b.latitude, b.longitude)


def overall_score(distance, category, image, text_score):
    radius = get_setting("DUPLICATE_RADIUS_METERS", current_app.config["DUPLICATE_RADIUS_METERS"], float)
    location_score = max(0.0, min(1.0, 1.0 - distance / max(radius, 1.0)))
    weights = {
        "location": get_setting("DUPLICATE_LOCATION_WEIGHT", 0.30, float),
        "category": get_setting("DUPLICATE_CATEGORY_WEIGHT", 0.20, float),
        "image": get_setting("DUPLICATE_IMAGE_WEIGHT", 0.30, float),
        "text": get_setting("DUPLICATE_TEXT_WEIGHT", 0.20, float),
    }
    total = sum(weights.values()) or 1.0
    return ((location_score * weights["location"] + category * weights["category"] + image * weights["image"] + text_score * weights["text"]) / total)


def should_create_candidate(distance, category, image, text_score, score, threshold, radius):
    """Keep likely nearby duplicates reviewable even when one signal is weak."""
    if score >= threshold:
        return True

    radius = max(float(radius), 1.0)
    same_category = category >= 0.99
    if same_category and distance <= min(30.0, radius * 0.3):
        return True
    if same_category and distance <= radius * 0.5 and max(image, text_score) >= 0.25:
        return True
    if distance <= radius * 0.35 and image >= 0.85 and text_score >= 0.15:
        return True
    return False


def analyze_duplicates(report, commit=True):
    candidates = []
    radius = max(1.0, get_setting("DUPLICATE_RADIUS_METERS", current_app.config["DUPLICATE_RADIUS_METERS"], float))
    threshold = get_setting(
        "DUPLICATE_CANDIDATE_THRESHOLD",
        current_app.config.get("DUPLICATE_CANDIDATE_THRESHOLD", 0.45),
        float,
    )
    for existing in location_candidates(report):
        # Store each pair once, with the newer report in the `new` column.
        if existing.id >= report.id:
            continue
        dist = distance_meters(report, existing)
        cat = category_similarity(report, existing)
        image = perceptual_similarity(report.image_path, existing.image_path)
        # Compare normalized English text for accurate cross-lingual duplicate matching
        text_a = getattr(report, 'translated_text', None) or report.description
        text_b = getattr(existing, 'translated_text', None) or existing.description
        txt = text_similarity(text_a, text_b)
        score = overall_score(dist, cat, image, txt)
        if should_create_candidate(dist, cat, image, txt, score, threshold, radius):
            already = DuplicateCandidate.query.filter(or_(
                (DuplicateCandidate.new_report_id == report.id) & (DuplicateCandidate.existing_report_id == existing.id),
                (DuplicateCandidate.new_report_id == existing.id) & (DuplicateCandidate.existing_report_id == report.id),
            )).first()
            if already:
                continue
            cand = DuplicateCandidate(
                new_report_id=report.id,
                existing_report_id=existing.id,
                distance_meters=dist,
                category_similarity=cat,
                image_similarity=image,
                text_similarity=txt,
                overall_similarity=score,
                decision="PENDING",
            )
            db.session.add(cand)
            candidates.append(cand)
    if commit:
        db.session.commit()
    return candidates
