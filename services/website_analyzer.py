"""Website technical analyzer with HTTP/HTML inspection and optional Google Lighthouse.

Evaluates:
- Availability & HTTP status
- HTTPS usage
- Response time & payload size
- Mobile adaptation (viewport meta + responsive CSS indicators)
- Main business sections presence
- Navigation structure & usability heuristics
- Contact information presence on the site
- Optional Google Lighthouse mobile audit (Performance, Accessibility, SEO)

All findings are strictly technical triage signals — never definitive judgments
about overall business quality from a single metric.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from services.utils import extract_domain, normalize_website_url

logger = logging.getLogger(__name__)

MAX_HTML_BYTES = 1_500_000  # Cap download at 1.5 MB to protect memory and speed

SOCIAL_OR_DIRECTORY_DOMAINS = (
    "instagram.com",
    "vk.com",
    "t.me",
    "telegram.me",
    "wa.me",
    "api.whatsapp.com",
    "whatsapp.com",
    "facebook.com",
    "fb.com",
    "tiktok.com",
    "youtube.com",
    "youtu.be",
    "ok.ru",
    "taplink.cc",
    "taplink.ru",
    "linktr.ee",
    "mssg.me",
    "hipolink.me",
    "2gis.kz",
    "2gis.ru",
    "yandex.kz",
    "yandex.ru",
    "olx.kz",
    "kaspi.kz",
)

SECTION_PATTERNS: dict[str, tuple[str, ...]] = {
    "Услуги / Каталог": (
        "услуг",
        "каталог",
        "меню",
        "товар",
        "направлен",
        "процедур",
        "программ",
        "курс",
        "номер",
        "services",
        "catalog",
        "menu",
        "products",
    ),
    "О компании": (
        "о нас",
        "о компан",
        "о клиник",
        "о салон",
        "о центр",
        "о студ",
        "преимуществ",
        "почему мы",
        "about",
    ),
    "Цены / Прайс": (
        "цен",
        "прайс",
        "тариф",
        "стоимост",
        "акци",
        "price",
        "pricing",
    ),
    "Портфолио / Отзывы": (
        "портфол",
        "наши работ",
        "галере",
        "проект",
        "отзыв",
        "кейс",
        "portfolio",
        "reviews",
        "gallery",
    ),
    "Контакты": (
        "контакт",
        "адрес",
        "как добраться",
        "схема проезда",
        "обратная связь",
        "связаться",
        "contact",
    ),
}

PHONE_REGEX = re.compile(
    r"(?:\+7|8)[\s\-\(\)]*(?:\d[\s\-\(\)]*){10}|(?:\+?7[\s\-]?)?\(?\d{3,4}\)?[\s\-]?\d{2,3}[\s\-]?\d{2}[\s\-]?\d{2}"
)
EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")

BROWSER_CANDIDATES_WINDOWS = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


@dataclass(slots=True)
class LighthouseEnvironment:
    available: bool
    lighthouse_cmd: list[str] = field(default_factory=list)
    browser_path: str | None = None
    reason: str = ""


@dataclass(slots=True)
class WebsiteAnalysisResult:
    url_checked: str
    final_url: str | None = None
    is_reachable: bool = False
    http_status: int | None = None
    error_message: str | None = None

    uses_https: bool = False
    response_time_ms: int | None = None
    page_size_kb: float | None = None

    has_viewport_meta: bool = False
    has_responsive_css: bool = False
    mobile_friendly: bool = False

    has_title: bool = False
    page_title: str | None = None
    has_main_sections: bool = False
    detected_sections: list[str] = field(default_factory=list)

    navigation_score: int | None = None
    navigation_details: str | None = None

    has_contacts: bool = False
    detected_contacts: dict[str, Any] = field(default_factory=dict)
    is_social_or_directory_only: bool = False

    lighthouse_used: bool = False
    lighthouse_performance: int | None = None
    lighthouse_mobile_score: int | None = None
    lighthouse_accessibility: int | None = None
    lighthouse_seo: int | None = None
    lighthouse_error: str | None = None

    quality_summary: str = ""


def detect_lighthouse_environment() -> LighthouseEnvironment:
    """Detect whether Google Lighthouse CLI and Chromium/Chrome/Edge are available."""
    browser_path = (
        os.environ.get("CHROME_PATH")
        or shutil.which("chrome")
        or shutil.which("google-chrome")
        or shutil.which("chromium")
        or shutil.which("msedge")
    )
    if not browser_path:
        for candidate in BROWSER_CANDIDATES_WINDOWS:
            if Path(candidate).exists():
                browser_path = candidate
                break

    lighthouse_bin = shutil.which("lighthouse") or shutil.which("lighthouse.cmd")
    npx_bin = shutil.which("npx") or shutil.which("npx.cmd")

    if not browser_path:
        return LighthouseEnvironment(
            available=False,
            reason="Не найден браузер Chromium/Chrome/Edge для запуска Google Lighthouse. Используется встроенный HTTP/HTML-анализатор.",
        )

    if lighthouse_bin:
        return LighthouseEnvironment(
            available=True,
            lighthouse_cmd=[lighthouse_bin],
            browser_path=browser_path,
            reason=f"Google Lighthouse CLI готов к работе (браузер: {Path(browser_path).name}).",
        )

    if npx_bin:
        return LighthouseEnvironment(
            available=False,
            lighthouse_cmd=[npx_bin, "--no-install", "lighthouse"],
            browser_path=browser_path,
            reason=(
                "Google Lighthouse CLI не установлен глобально. Установите командой "
                "«npm install -g lighthouse» для активации аудита Lighthouse; сейчас работает встроенный HTTP/HTML-анализатор."
            ),
        )

    return LighthouseEnvironment(
        available=False,
        browser_path=browser_path,
        reason=(
            "Google Lighthouse CLI не обнаружен (требуется Node.js + npm install -g lighthouse). "
            "Встроенный анализатор (доступность, HTTPS, мобильность, скорость, разделы, контакты) работает полностью."
        ),
    )


def normalize_url(url: str) -> str:
    return normalize_website_url(url) or ""


def is_social_or_directory_url(url: str) -> bool:
    host = extract_domain(url)
    if not host:
        return False
    return any(host == domain or host.endswith(f".{domain}") for domain in SOCIAL_OR_DIRECTORY_DOMAINS)


class WebsiteAnalyzer:
    """Async website quality & technical readiness analyzer."""

    def __init__(
        self,
        *,
        timeout_sec: int = 12,
        use_lighthouse: bool = True,
        lighthouse_timeout_sec: int = 45,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.timeout_sec = max(3, int(timeout_sec))
        self.use_lighthouse = bool(use_lighthouse)
        self.lighthouse_timeout_sec = max(15, int(lighthouse_timeout_sec))
        self._external_client = client

    async def analyze(self, raw_url: str) -> WebsiteAnalysisResult:
        normalized = normalize_url(raw_url)
        if not normalized:
            return WebsiteAnalysisResult(
                url_checked="",
                is_reachable=False,
                error_message="Пустой URL сайта.",
                quality_summary="URL сайта не указан.",
            )

        result = WebsiteAnalysisResult(
            url_checked=normalized,
            is_social_or_directory_only=is_social_or_directory_url(normalized),
        )

        # Fetch page (try HTTPS first if original had no scheme; fallback to HTTP on TLS error)
        fetched, elapsed_ms, fetch_error = await self._fetch_url(raw_url, normalized)
        result.response_time_ms = elapsed_ms

        if fetched is None:
            result.is_reachable = False
            result.error_message = fetch_error or "Не удалось подключиться к сайту."
            result.quality_summary = (
                f"Сайт не открылся автоматически ({result.error_message}). "
                "Рекомендуется ручная проверка в браузере."
            )
            return result

        status_code, final_url, content_type, content_bytes, text_body = fetched
        result.http_status = status_code
        result.final_url = final_url
        result.uses_https = result.final_url.lower().startswith("https://")
        result.page_size_kb = round(len(content_bytes) / 1024.0, 1)

        if status_code >= 400:
            result.is_reachable = False
            result.error_message = f"Сервер вернул HTTP {status_code}"
            result.quality_summary = (
                f"Сайт вернул HTTP-статус {status_code}. "
                "Возможны технические неполадки или защита от автоматических запросов — требуется ручная проверка."
            )
            return result

        result.is_reachable = True
        if "text/html" in content_type or "application/xhtml" in content_type or not content_type:
            self._inspect_html(text_body, result)
        else:
            result.navigation_details = f"Ответ не является HTML-страницей ({content_type})."

        # Optional Google Lighthouse mobile audit for real standalone sites
        if self.use_lighthouse and result.is_reachable and not result.is_social_or_directory_only:
            await self._run_lighthouse(result.final_url or normalized, result)

        result.quality_summary = self._build_quality_summary(result)
        return result

    async def _fetch_url(
        self, raw_url: str, normalized: str
    ) -> tuple[tuple[int, str, str, bytes, str] | None, int | None, str | None]:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ru-RU,ru;q=0.9,kk;q=0.8,en;q=0.7",
        }

        urls_to_try = [normalized]
        if normalized.startswith("https://") and not raw_url.strip().lower().startswith("https://"):
            urls_to_try.append("http://" + normalized[len("https://") :])

        async def _stream_capped(client: httpx.AsyncClient, target: str) -> tuple[int, str, str, bytes, str]:
            async with client.stream("GET", target, headers=headers, follow_redirects=True) as resp:
                buf = bytearray()
                async for chunk in resp.aiter_bytes(chunk_size=16384):
                    buf.extend(chunk)
                    if len(buf) >= MAX_HTML_BYTES:
                        break
                raw_bytes = bytes(buf)
                encoding = resp.encoding or "utf-8"
                try:
                    text = raw_bytes.decode(encoding, errors="replace")
                except LookupError:
                    text = raw_bytes.decode("utf-8", errors="replace")
                ctype = (resp.headers.get("content-type") or "").lower()
                return resp.status_code, str(resp.url), ctype, raw_bytes, text

        last_error: str | None = None
        for idx, target in enumerate(urls_to_try):
            start = time.monotonic()
            try:
                if self._external_client is not None:
                    fetched = await _stream_capped(self._external_client, target)
                else:
                    async with httpx.AsyncClient(
                        timeout=httpx.Timeout(self.timeout_sec),
                        follow_redirects=True,
                        max_redirects=6,
                        verify=True,
                    ) as client:
                        fetched = await _stream_capped(client, target)
                elapsed_ms = int((time.monotonic() - start) * 1000)
                return fetched, elapsed_ms, None
            except httpx.TimeoutException:
                last_error = f"Таймаут загрузки ({self.timeout_sec} сек)"
            except httpx.TooManyRedirects:
                last_error = "Слишком много перенаправлений (цикл редиректов)"
            except httpx.ConnectError as exc:
                err_str = str(exc)
                if "CERTIFICATE" in err_str.upper() or "SSL" in err_str.upper():
                    last_error = "Ошибка SSL-сертификата HTTPS"
                    if idx == 0 and target.startswith("https://") and len(urls_to_try) == 1:
                        urls_to_try.append("http://" + target[len("https://") :])
                        continue
                else:
                    last_error = "Не удалось установить соединение (домен недоступен или DNS-ошибка)"
            except (httpx.HTTPError, ValueError, UnicodeError) as exc:
                last_error = f"Ошибка запроса: {exc.__class__.__name__}"

        return None, None, last_error

    def _inspect_html(self, html: str, result: WebsiteAnalysisResult) -> None:
        try:
            soup = BeautifulSoup(html, "lxml")
        except Exception:
            soup = BeautifulSoup(html, "html.parser")

        # Title
        title_tag = soup.find("title")
        if title_tag and title_tag.get_text(strip=True):
            result.has_title = True
            result.page_title = title_tag.get_text(strip=True)[:280]

        # Mobile viewport meta & responsive hints
        viewport = soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)})
        viewport_content = (viewport.get("content") or "").lower() if viewport else ""
        result.has_viewport_meta = "width=device-width" in viewport_content or "initial-scale" in viewport_content

        html_lower = html.lower()
        responsive_signals = [
            "@media" in html_lower,
            "bootstrap" in html_lower,
            "tailwind" in html_lower,
            "tilda" in html_lower,
            "flex" in html_lower and "grid" in html_lower,
            bool(soup.find("link", attrs={"media": re.compile(r"max-width|min-width", re.I)})),
        ]
        result.has_responsive_css = any(responsive_signals)
        # Check for outdated table-only layouts without viewport
        result.mobile_friendly = result.has_viewport_meta and (
            result.has_responsive_css or len(html) < 200_000
        )

        # Navigation structure & usability heuristic
        nav_score, nav_details = self._evaluate_navigation(soup)
        result.navigation_score = nav_score
        result.navigation_details = nav_details

        # Main sections detection
        searchable_text = " ".join(
            el.get_text(" ", strip=True).lower()
            for el in soup.find_all(["h1", "h2", "h3", "nav", "header", "a", "button", "footer"])
        )
        detected_sections: list[str] = []
        for section_name, keywords in SECTION_PATTERNS.items():
            if any(kw in searchable_text for kw in keywords):
                detected_sections.append(section_name)
        result.detected_sections = detected_sections
        result.has_main_sections = len(detected_sections) >= 2

        # Contact information detection
        contacts = self._extract_contacts(soup)
        result.detected_contacts = contacts
        result.has_contacts = bool(
            contacts["phones"]
            or contacts["emails"]
            or contacts["messengers"]
            or contacts["has_contact_page"]
        )

    def _evaluate_navigation(self, soup: BeautifulSoup) -> tuple[int, str]:
        score = 0
        notes: list[str] = []

        header = soup.find("header")
        nav = soup.find("nav")
        footer = soup.find("footer")

        if header:
            score += 20
        else:
            notes.append("нет тега <header>")

        if nav:
            score += 25
        else:
            notes.append("нет явного блока <nav>")

        nav_container = nav or header or soup
        nav_links = [
            a
            for a in nav_container.find_all("a", href=True)
            if (a.get_text(strip=True) or a.get("aria-label"))
        ]
        link_count = len(nav_links)

        if 3 <= link_count <= 25:
            score += 30
        elif 1 <= link_count < 3:
            score += 12
            notes.append(f"мало пунктов навигации ({link_count})")
        elif link_count > 25:
            score += 15
            notes.append(f"перегруженная шапка/меню ({link_count} ссылок)")
        else:
            notes.append("не найдены навигационные ссылки")

        # Check heading structure (H1 present)
        if soup.find("h1"):
            score += 15
        else:
            notes.append("отсутствует заголовок H1")

        # Footer or mobile menu presence
        if footer:
            score += 10
        else:
            notes.append("нет блока <footer>")

        score = max(0, min(100, score))
        if not notes:
            details = f"Структурированная навигация ({link_count} ссылок, header/nav/footer и H1 присутствуют)."
        else:
            details = "Замечания по навигации: " + "; ".join(notes) + "."
        return score, details

    def _extract_contacts(self, soup: BeautifulSoup) -> dict[str, Any]:
        phones: list[str] = []
        emails: list[str] = []
        messengers: list[str] = []
        has_contact_page = False

        for a in soup.find_all("a", href=True):
            href = str(a.get("href") or "").strip()
            href_lower = href.lower()
            text_lower = a.get_text(" ", strip=True).lower()

            if href_lower.startswith("tel:"):
                val = href[4:].strip()
                if val and val not in phones:
                    phones.append(val)
            elif href_lower.startswith("mailto:"):
                val = href[7:].split("?")[0].strip()
                if val and val not in emails:
                    emails.append(val)
            elif any(m in href_lower for m in ("wa.me", "whatsapp.com", "t.me/", "instagram.com", "vk.com")):
                if href not in messengers:
                    messengers.append(href)

            if any(token in href_lower or token in text_lower for token in ("contact", "контакт", "адрес")):
                has_contact_page = True

        # Strip script/style before regex scanning visible text
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        visible_text = soup.get_text(" ", strip=True)

        for match in PHONE_REGEX.findall(visible_text):
            cleaned = re.sub(r"\s+", " ", match).strip()
            digits = re.sub(r"\D", "", cleaned)
            if 10 <= len(digits) <= 12 and cleaned not in phones:
                phones.append(cleaned)
                if len(phones) >= 5:
                    break

        for match in EMAIL_REGEX.findall(visible_text):
            low = match.lower()
            if not low.endswith((".png", ".jpg", ".jpeg", ".svg", ".webp", ".css", ".js")):
                if match not in emails:
                    emails.append(match)
                    if len(emails) >= 5:
                        break

        return {
            "phones": phones[:5],
            "emails": emails[:5],
            "messengers": messengers[:5],
            "has_contact_page": has_contact_page,
        }

    async def _run_lighthouse(self, url: str, result: WebsiteAnalysisResult) -> None:
        env = detect_lighthouse_environment()
        if not env.available or not env.lighthouse_cmd:
            result.lighthouse_error = env.reason
            return

        with tempfile.TemporaryDirectory(prefix="leadhunter_lh_") as tmpdir:
            report_path = Path(tmpdir) / "report.json"
            cmd = [
                *env.lighthouse_cmd,
                url,
                "--output=json",
                f"--output-path={report_path}",
                "--only-categories=performance,accessibility,seo",
                "--form-factor=mobile",
                "--quiet",
                '--chrome-flags=--headless=new --no-sandbox --disable-gpu',
            ]
            proc_env = os.environ.copy()
            if env.browser_path:
                proc_env["CHROME_PATH"] = env.browser_path

            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=proc_env,
                )
                _, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=self.lighthouse_timeout_sec
                )
                if proc.returncode != 0 or not report_path.exists():
                    err_snippet = stderr.decode("utf-8", errors="ignore").strip()[:300]
                    result.lighthouse_error = (
                        f"Google Lighthouse завершился с кодом {proc.returncode}: {err_snippet or 'не удалось сформировать отчёт'}."
                    )
                    return

                data = json.loads(report_path.read_text(encoding="utf-8"))
                categories = data.get("categories") or {}
                perf = categories.get("performance", {}).get("score")
                acc = categories.get("accessibility", {}).get("score")
                seo = categories.get("seo", {}).get("score")

                result.lighthouse_used = True
                if isinstance(perf, (int, float)):
                    result.lighthouse_performance = int(round(perf * 100))
                    result.lighthouse_mobile_score = result.lighthouse_performance
                if isinstance(acc, (int, float)):
                    result.lighthouse_accessibility = int(round(acc * 100))
                if isinstance(seo, (int, float)):
                    result.lighthouse_seo = int(round(seo * 100))

                # Refine mobile_friendly using Lighthouse viewport audit if present
                audits = data.get("audits") or {}
                vp_audit = audits.get("viewport", {}).get("score")
                if vp_audit == 0:
                    result.mobile_friendly = False
            except asyncio.TimeoutError:
                result.lighthouse_error = (
                    f"Таймаут аудита Google Lighthouse ({self.lighthouse_timeout_sec} сек)."
                )
            except Exception as exc:
                logger.warning("Lighthouse execution failed for %s: %s", url, exc)
                result.lighthouse_error = f"Ошибка запуска Google Lighthouse: {exc}"

    def _build_quality_summary(self, result: WebsiteAnalysisResult) -> str:
        if result.is_social_or_directory_only:
            return (
                "Указанная ссылка ведёт на страницу в соцсети, мессенджер или агрегатор, "
                "а не на собственный сайт компании. Стоит рассмотреть предложение по разработке полноценного сайта."
            )

        issues: list[str] = []
        strengths: list[str] = []

        if result.uses_https:
            strengths.append("работает по HTTPS")
        else:
            issues.append("отсутствует HTTPS")

        if result.mobile_friendly:
            strengths.append("присутствует мобильная адаптация")
        else:
            issues.append("признаки слабой мобильной адаптации")

        if result.lighthouse_used and result.lighthouse_performance is not None:
            if result.lighthouse_performance < 50:
                issues.append(f"низкая производительность Lighthouse ({result.lighthouse_performance}/100)")
            elif result.lighthouse_performance < 75:
                issues.append(f"средняя производительность Lighthouse ({result.lighthouse_performance}/100)")
            else:
                strengths.append(f"высокая производительность Lighthouse ({result.lighthouse_performance}/100)")
        elif result.response_time_ms is not None:
            if result.response_time_ms >= 3000:
                issues.append(f"медленный отклик ({result.response_time_ms} мс)")
            elif result.response_time_ms >= 1500:
                issues.append(f"замедленный отклик ({result.response_time_ms} мс)")
            else:
                strengths.append(f"быстрый отклик ({result.response_time_ms} мс)")

        if result.has_contacts:
            strengths.append("контакты найдены на странице")
        else:
            issues.append("не обнаружены контакты на главной странице")

        if not result.has_main_sections:
            issues.append("недостаточно базовых разделов")
        if result.navigation_score is not None and result.navigation_score < 50:
            issues.append("слабая структура навигации")

        parts: list[str] = []
        if issues:
            parts.append("Выявлены технические зоны роста: " + ", ".join(issues) + ".")
        if strengths:
            parts.append("Положительные сигналы: " + ", ".join(strengths) + ".")
        parts.append(
            "Примечание: автоматический анализ отражает технические показатели и служит для первичной сортировки, "
            "а не окончательным выводом о качестве бизнеса."
        )
        return " ".join(parts)
