from services.lead_scorer import calculate_lead_score


def test_no_website_high_priority_with_phone_and_reviews():
    res = calculate_lead_score(
        website=None,
        contacts_available=True,
        phone="+7 (7182) 55-11-22",
        socials=["instagram: https://instagram.com/pvl_cafe"],
        rating=4.6,
        review_count=42,
    )
    assert res.website_status == "no_website"
    assert res.score == 100
    assert res.priority == "high"
    codes = {r.code for r in res.reasons}
    assert {"no_website", "has_phone", "socials_only", "active_business"} == codes


def test_contacts_unavailable_does_not_fake_no_website():
    res = calculate_lead_score(
        website=None,
        contacts_available=False,
        phone=None,
    )
    assert res.website_status == "contacts_unavailable"
    assert res.score == 25
    assert res.priority == "low"
    assert len(res.reasons) == 1
    assert res.reasons[0].code == "contacts_unavailable"


def test_unreachable_website_scoring():
    res = calculate_lead_score(
        website="https://broken-site.kz",
        contacts_available=True,
        phone="+7 701 123 45 67",
        rating=4.2,
        review_count=12,
        analysis={
            "is_reachable": False,
            "http_status": 503,
            "error_message": "Сервер вернул HTTP 503",
        },
    )
    assert res.website_status == "unreachable"
    assert res.score == 80
    assert res.priority == "high"
    assert any(r.code == "website_unreachable" for r in res.reasons)


def test_weak_reachable_website_needs_review():
    res = calculate_lead_score(
        website="http://old-stomatologia.kz",
        contacts_available=True,
        analysis={
            "is_reachable": True,
            "uses_https": False,
            "mobile_friendly": False,
            "has_contacts": False,
            "has_main_sections": False,
            "navigation_score": 30,
            "response_time_ms": 3800,
            "lighthouse_used": False,
            "is_social_or_directory_only": False,
        },
    )
    assert res.website_status == "needs_review"
    assert res.score == 90
    assert res.priority == "high"
    codes = {r.code for r in res.reasons}
    assert {
        "poor_mobile",
        "slow_response",
        "missing_site_contacts",
        "no_https",
        "missing_sections",
        "weak_navigation",
    } == codes


def test_modern_working_website_low_priority():
    res = calculate_lead_score(
        website="https://modern-studio.kz",
        contacts_available=True,
        analysis={
            "is_reachable": True,
            "uses_https": True,
            "mobile_friendly": True,
            "has_contacts": True,
            "has_main_sections": True,
            "navigation_score": 90,
            "response_time_ms": 420,
            "lighthouse_used": True,
            "lighthouse_performance": 92,
            "lighthouse_mobile_score": 90,
            "is_social_or_directory_only": False,
        },
    )
    assert res.website_status == "modern_working"
    assert res.score == 0
    assert res.priority == "low"
    assert res.reasons[0].code == "modern_site"


def test_social_link_as_website_flagged():
    res = calculate_lead_score(
        website="https://instagram.com/pvl_flowers",
        contacts_available=True,
        phone="+7 777 000 11 22",
        analysis={
            "is_reachable": True,
            "uses_https": True,
            "is_social_or_directory_only": True,
        },
    )
    assert res.website_status == "needs_review"
    assert res.score == 60
    assert res.priority == "medium"
    assert any(r.code == "social_instead_of_site" for r in res.reasons)
