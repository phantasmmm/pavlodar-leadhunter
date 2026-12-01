"""Transparent Lead Score engine (0..100) with explicit reason breakdowns.

Lead Score is strictly a prioritization/sorting helper for web development
outreach — NOT a guaranteed purchase forecast.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

from database.models import Company, WebsiteAnalysis


@dataclass(slots=True)
class ScoreReason:
    code: str
    label: str
    points: int
    detail: str


@dataclass(slots=True)
class LeadScoreResult:
    score: int
    priority: str  # high | medium | low
    website_status: str  # no_website | needs_review | unreachable | modern_working | contacts_unavailable
    reasons: list[ScoreReason]

    def to_reasons_json(self) -> str:
        return json.dumps([asdict(r) for r in self.reasons], ensure_ascii=False)


def _priority_from_score(score: int) -> str:
    if score >= 70:
        return "high"
    if score >= 40:
        return "medium"
    return "low"


def calculate_lead_score(
    *,
    website: str | None,
    contacts_available: bool = True,
    phone: str | None = None,
    socials: list[str] | None = None,
    rating: float | None = None,
    review_count: int | None = None,
    confidence: float | None = None,
    operating_status: str | None = None,
    analysis: WebsiteAnalysis | dict[str, Any] | None = None,
) -> LeadScoreResult:
    """Compute deterministic, fully transparent 0-100 lead score and website status."""
    reasons: list[ScoreReason] = []
    clean_website = (website or "").strip()
    socials_list = socials or []
    is_closed = (operating_status or "").lower() in {"permanently_closed", "temporarily_closed"}

    # 1. Legacy/restricted source case where contacts were explicitly unavailable
    if not clean_website and not contacts_available:
        reasons.append(
            ScoreReason(
                code="contacts_unavailable",
                label="Контакты не возвращены источником",
                points=25,
                detail="Источник не вернул блок контактов — наличие сайта требуется проверить вручную.",
            )
        )
        score = 25
        return LeadScoreResult(
            score=score,
            priority=_priority_from_score(score),
            website_status="contacts_unavailable",
            reasons=reasons,
        )

    # 2. No website listed in Overture Maps / OpenStreetMap
    if not clean_website:
        reasons.append(
            ScoreReason(
                code="no_website",
                label="Отсутствует собственный сайт",
                points=65,
                detail="В карточке компании (Overture Maps / OpenStreetMap) не указан веб-сайт — потенциально интересный клиент.",
            )
        )
        if phone and phone.strip():
            reasons.append(
                ScoreReason(
                    code="has_phone",
                    label="Есть телефон для связи",
                    points=15,
                    detail=f"Доступен контактный номер ({phone.strip()}) для прямого выхода на компанию.",
                )
            )
        if socials_list:
            reasons.append(
                ScoreReason(
                    code="socials_only",
                    label="Использует только соцсети/мессенджеры",
                    points=10,
                    detail=f"Найдены ссылки на соцсети ({len(socials_list)}), но нет собственного сайта.",
                )
            )
        if confidence is not None and confidence >= 0.7:
            reasons.append(
                ScoreReason(
                    code="high_confidence",
                    label="Высокая достоверность записи (Overture)",
                    points=10,
                    detail=f"Уровень confidence в Overture Maps: {confidence:.2f} (подтверждённый объект).",
                )
            )
        elif (review_count is not None and review_count >= 10) or (
            rating is not None and rating >= 4.0 and (review_count or 0) >= 3
        ):
            reasons.append(
                ScoreReason(
                    code="active_business",
                    label="Активный бизнес",
                    points=10,
                    detail=f"Рейтинг {rating if rating is not None else '—'}, отзывов: {review_count or 0}.",
                )
            )

        total = min(100, sum(r.points for r in reasons))
        if is_closed:
            penalty = min(40, total)
            reasons.append(
                ScoreReason(
                    code="operating_status_closed",
                    label="Статус работы: закрыта / временно закрыта",
                    points=-penalty,
                    detail=f"Указан operating_status={operating_status} — требуется проверка актуальности бизнеса.",
                )
            )
            total = max(0, total - penalty)

        return LeadScoreResult(
            score=total,
            priority=_priority_from_score(total),
            website_status="no_website",
            reasons=reasons,
        )

    # 3. Website exists, but technical analysis has not run yet
    if analysis is None:
        reasons.append(
            ScoreReason(
                code="website_not_analyzed",
                label="Сайт найден — ожидает проверки",
                points=35,
                detail=f"Указан сайт ({clean_website}), но технический аудит ещё не выполнен.",
            )
        )
        score = 35
        return LeadScoreResult(
            score=score,
            priority=_priority_from_score(score),
            website_status="needs_review",
            reasons=reasons,
        )

    def _get(attr: str, default: Any = None) -> Any:
        if isinstance(analysis, dict):
            return analysis.get(attr, default)
        return getattr(analysis, attr, default)

    is_reachable = bool(_get("is_reachable", False))
    http_status = _get("http_status")
    error_message = _get("error_message")

    # 4. Website is unreachable / broken
    if not is_reachable:
        err_detail = error_message or (f"HTTP {http_status}" if http_status else "нет ответа сервера")
        reasons.append(
            ScoreReason(
                code="website_unreachable",
                label="Сайт не открывается",
                points=55,
                detail=f"Не удалось открыть {clean_website} ({err_detail}). Требуется ручная проверка.",
            )
        )
        if phone and phone.strip():
            reasons.append(
                ScoreReason(
                    code="has_phone",
                    label="Есть телефон для связи",
                    points=15,
                    detail=f"Доступен номер ({phone.strip()}) для уточнения статуса сайта.",
                )
            )
        if (confidence is not None and confidence >= 0.7) or (
            review_count is not None and review_count >= 5
        ):
            reasons.append(
                ScoreReason(
                    code="verified_record",
                    label="Подтверждённая запись в источнике",
                    points=10,
                    detail=(
                        f"Уверенность Overture: {confidence:.2f}."
                        if confidence is not None
                        else f"Отзывов: {review_count}."
                    ),
                )
            )
        total = min(100, sum(r.points for r in reasons))
        return LeadScoreResult(
            score=total,
            priority=_priority_from_score(total),
            website_status="unreachable",
            reasons=reasons,
        )

    # 5. Website is reachable — score concrete technical weaknesses
    is_social_only = bool(_get("is_social_or_directory_only", False))
    uses_https = bool(_get("uses_https", False))
    mobile_friendly = bool(_get("mobile_friendly", False))
    has_contacts = bool(_get("has_contacts", False))
    has_main_sections = bool(_get("has_main_sections", False))
    navigation_score = _get("navigation_score")
    response_time_ms = _get("response_time_ms")
    lighthouse_used = bool(_get("lighthouse_used", False))
    lh_perf = _get("lighthouse_performance")
    lh_mobile = _get("lighthouse_mobile_score")

    if is_social_only:
        reasons.append(
            ScoreReason(
                code="social_instead_of_site",
                label="Вместо сайта указана соцсеть / визитка",
                points=45,
                detail=f"Ссылка ({clean_website}) ведёт на соцсеть/агрегатор, а не на собственный сайт компании.",
            )
        )
        if phone and phone.strip():
            reasons.append(
                ScoreReason(
                    code="has_phone",
                    label="Есть телефон для связи",
                    points=15,
                    detail=f"Контактный номер: {phone.strip()}.",
                )
            )
        if confidence is not None and confidence >= 0.7:
            reasons.append(
                ScoreReason(
                    code="high_confidence",
                    label="Подтверждённая запись в Overture",
                    points=10,
                    detail=f"Уровень confidence: {confidence:.2f}.",
                )
            )
        total = min(100, sum(r.points for r in reasons))
        return LeadScoreResult(
            score=total,
            priority=_priority_from_score(total),
            website_status="needs_review",
            reasons=reasons,
        )

    # Mobile adaptation
    if not mobile_friendly or (lh_mobile is not None and lh_mobile < 50):
        reasons.append(
            ScoreReason(
                code="poor_mobile",
                label="Плохая мобильная адаптация",
                points=22,
                detail=(
                    f"Мобильный балл Lighthouse: {lh_mobile}/100"
                    if lh_mobile is not None and lh_mobile < 50
                    else "Отсутствует корректный viewport или признаки адаптивной вёрстки."
                ),
            )
        )
    elif lh_mobile is not None and lh_mobile < 70:
        reasons.append(
            ScoreReason(
                code="moderate_mobile",
                label="Мобильная версия требует оптимизации",
                points=10,
                detail=f"Мобильная производительность Lighthouse: {lh_mobile}/100.",
            )
        )

    # Performance / load speed
    if lighthouse_used and lh_perf is not None:
        if lh_perf < 50:
            reasons.append(
                ScoreReason(
                    code="low_lighthouse_perf",
                    label="Низкая производительность (Lighthouse)",
                    points=20,
                    detail=f"Google Lighthouse Performance: {lh_perf}/100.",
                )
            )
        elif lh_perf < 75:
            reasons.append(
                ScoreReason(
                    code="medium_lighthouse_perf",
                    label="Средняя производительность (Lighthouse)",
                    points=10,
                    detail=f"Google Lighthouse Performance: {lh_perf}/100.",
                )
            )
    elif response_time_ms is not None:
        if response_time_ms >= 3000:
            reasons.append(
                ScoreReason(
                    code="slow_response",
                    label="Низкая скорость загрузки сайта",
                    points=20,
                    detail=f"Время ответа главной страницы: {response_time_ms} мс (> 3 сек).",
                )
            )
        elif response_time_ms >= 1500:
            reasons.append(
                ScoreReason(
                    code="moderate_response",
                    label="Замедленная загрузка сайта",
                    points=10,
                    detail=f"Время ответа главной страницы: {response_time_ms} мс (1.5–3 сек).",
                )
            )

    # Missing contact info on the site
    if not has_contacts:
        reasons.append(
            ScoreReason(
                code="missing_site_contacts",
                label="Отсутствует контактная информация на сайте",
                points=18,
                detail="На главной странице не найдены телефоны, email, мессенджеры или ссылка на страницу контактов.",
            )
        )

    # HTTPS
    if not uses_https:
        reasons.append(
            ScoreReason(
                code="no_https",
                label="Сайт работает без HTTPS",
                points=12,
                detail="Нет защищённого HTTPS-соединения — браузеры помечают сайт как небезопасный.",
            )
        )

    # Main sections
    if not has_main_sections:
        reasons.append(
            ScoreReason(
                code="missing_sections",
                label="Не хватает основных разделов сайта",
                points=10,
                detail="Не обнаружены стандартные разделы (услуги/каталог, о компании, цены, контакты).",
            )
        )

    # Navigation usability
    if navigation_score is not None and navigation_score < 50:
        reasons.append(
            ScoreReason(
                code="weak_navigation",
                label="Слабая структура навигации",
                points=8,
                detail=f"Оценка структуры навигации: {navigation_score}/100.",
            )
        )

    total = min(100, sum(r.points for r in reasons))

    if total >= 35 or not uses_https or not mobile_friendly:
        website_status = "needs_review"
    else:
        website_status = "modern_working"
        if not reasons:
            reasons.append(
                ScoreReason(
                    code="modern_site",
                    label="Современный и рабочий сайт",
                    points=0,
                    detail="Сайт открывается по HTTPS, адаптирован под мобильные устройства и содержит контакты — низкий приоритет.",
                )
            )

    return LeadScoreResult(
        score=total,
        priority=_priority_from_score(total),
        website_status=website_status,
        reasons=reasons,
    )


def apply_scoring_to_company(
    company: Company,
    latest_analysis: WebsiteAnalysis | None = None,
) -> LeadScoreResult:
    """Recalculate and assign lead_score, lead_priority, website_status, and score_reasons_json."""
    try:
        socials = json.loads(company.socials_json or "[]")
        if not isinstance(socials, list):
            socials = []
    except ValueError:
        socials = []

    result = calculate_lead_score(
        website=company.website,
        contacts_available=company.contacts_available,
        phone=company.phone,
        socials=socials,
        rating=company.rating,
        review_count=company.review_count,
        confidence=company.confidence,
        operating_status=company.operating_status,
        analysis=latest_analysis,
    )
    company.lead_score = result.score
    company.lead_priority = result.priority
    company.website_status = result.website_status
    company.score_reasons_json = result.to_reasons_json()
    return result
