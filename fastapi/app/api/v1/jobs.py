from __future__ import annotations

import re
from typing import Annotated, Any

from app.api.dependencies import rate_limit_api
from app.core.security.rate_limit import api_rate_limiter, client_ip
from app.core.logging.logger import get_logger
from app.core.scrape_quota import daily_scrape_quota
from app.ingestion.sources import COMMERCIAL_FREE_SOURCES, COMMERCIAL_PRO_SOURCES
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.application.services.apply_service import ApplyError, ApplyService
from backend.application.services.billing import (
    blocked_restricted_sources,
    filter_sources_for_user,
    limits_for_user,
)
from backend.application.services.duplicate_detection import (
    DuplicateDetectionService,
    JobCandidate,
)
from backend.application.services.job_ingestion import JobIngestionService
from backend.application.services.page_type import classify_page_type, is_non_opportunity_noise
from backend.application.services.proposal_draft import ProposalDraftService
from backend.application.services.scrape_service import ScrapeService
from backend.infrastructure.repositories.job_repository import SQLAlchemyJobRepository
from database.core.session import get_db
from database.models.job import JobRecord
from database.models.preference import UserPreferences
from database.models.user import User
from fastapi import APIRouter, Depends, HTTPException, Query, Request

router = APIRouter(prefix="/jobs", tags=["jobs"])
duplicate_service = DuplicateDetectionService()
logger = get_logger(__name__)


def _is_listing_noise(job: JobRecord) -> bool:
    enrichment = getattr(job, "enrichment", None)
    return is_non_opportunity_noise(
        job.title,
        job.description,
        job.url,
        job.company,
        enrichment=enrichment if isinstance(enrichment, dict) else None,
    )


class JobIngestionRequest(BaseModel):
    source_name: str
    source_id: str
    title: str
    description: str
    url: str
    company: str | None = None
    location: str | None = None
    tags: list[str] = Field(default_factory=list)
    budget_min: float | None = None
    budget_max: float | None = None
    posted_at: str | None = None


class DuplicateCheckResponse(BaseModel):
    is_duplicate: bool
    confidence: float
    reasons: list[str]
    matched_job_id: int | None = None


class ScrapeRequest(BaseModel):
    sources: list[str] = Field(default_factory=lambda: list(COMMERCIAL_FREE_SOURCES))
    limit: int = Field(default=40, ge=1, le=100)
    notify_matches: bool = False
    query: str | None = None
    # Default sync so the UI always gets scrape stats. Queue only when workers are up.
    background: bool = False


class ApplyFormFields(BaseModel):
    proposal: str = Field(min_length=1)
    bid_amount: float | None = None
    currency: str = "USD"
    delivery_days: int | None = Field(default=7, ge=1, le=365)
    milestone_plan: str | None = None
    milestone_percentage: int | None = Field(default=100, ge=1, le=100)


class ApplyRequest(BaseModel):
    confirm: bool = False
    form_fields: ApplyFormFields


class JobOut(BaseModel):
    id: int
    source_name: str
    source_id: str
    canonical_id: str
    title: str
    description: str
    url: str
    company: str | None = None
    location: str | None = None
    tags: list = Field(default_factory=list)
    budget_min: float | None = None
    budget_max: float | None = None
    budget_label: str | None = None
    posted_at: str | None = None
    source_count: int | None = 1
    duplicate_confidence: float | None = None
    seniority: str | None = None
    analysis_summary: str | None = None
    enrichment: dict = Field(default_factory=dict)
    created_at: str | None = None
    description_excerpt: str | None = None
    full_description_available: bool = False
    source_attribution: str | None = None
    source_label: str | None = None
    apply_url: str | None = None
    is_expired: bool = False
    expired_at: str | None = None
    expired_reason: str | None = None
    work_type: str | None = "unknown"
    compensation_period: str | None = None
    compensation_currency: str | None = None
    first_seen_at: str | None = None
    last_seen_at: str | None = None
    last_checked_at: str | None = None
    inventory_state: str | None = "active"


import json

from app.core.redis_client import get_redis


@router.get("", response_model=dict)
async def list_jobs(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=10000),
    cursor: int | None = Query(
        None, description="Opaque pagination cursor = last seen job id (exclusive)"
    ),
    source: str | None = None,
    search: str | None = Query(None, max_length=120),
    include_expired: bool = Query(False),
) -> dict:
    await api_rate_limiter.check(
        f"public-jobs:{client_ip(request)}", limit=60, window_seconds=60
    )
    redis_client = await get_redis()
    cache_epoch = "0"
    if redis_client:
        try:
            raw_epoch = await redis_client.get("jobs_cache:epoch")
            cache_epoch = str(raw_epoch or "0")
        except Exception:
            cache_epoch = "0"
    cache_key = (
        f"jobs_cache:v6:{cache_epoch}:{limit}:{offset}:{cursor or 0}:"
        f"{source or 'all'}:{search or 'none'}:{int(include_expired)}"
    )

    if redis_client and cursor is None:
        try:
            cached = await redis_client.get(cache_key)
            if cached:
                return json.loads(cached)
        except Exception as e:
            import logging

            logging.getLogger(__name__).debug("Cache retrieval failed: %s", e)

    repo = SQLAlchemyJobRepository(session)
    # Over-fetch then drop board/hub/FTE noise so "Latest in the desk" is postings only.
    fetch_limit = min(max(limit * 3, limit + 16), 200)
    if cursor is not None:
        jobs = await repo.list_jobs_after_id(
            after_id=cursor,
            limit=fetch_limit,
            source=source,
            search=search,
            include_expired=include_expired,
        )
        total = await repo.count_jobs(
            source=source, search=search, include_expired=include_expired
        )
    else:
        jobs = await repo.list_jobs(
            limit=fetch_limit,
            offset=offset,
            source=source,
            search=search,
            include_expired=include_expired,
        )
        total = await repo.count_jobs(
            source=source, search=search, include_expired=include_expired
        )

    filtered: list = []
    for job in jobs:
        if _is_listing_noise(job):
            enrichment = getattr(job, "enrichment", None)
            page_type = classify_page_type(
                job.title,
                job.description,
                job.url,
                job.company,
                enrichment=enrichment if isinstance(enrichment, dict) else None,
            )
            import logging

            logging.getLogger("signaldesk.jobs").info(
                "list_jobs reject id=%s title=%r reason=non_opportunity_noise:%s",
                getattr(job, "id", None),
                (job.title or "")[:120],
                page_type,
            )
            continue
        filtered.append(job)
        if len(filtered) >= limit:
            break
    jobs = filtered

    from backend.application.services.budget_parser import describe_budget

    items = []
    for job in jobs:
        candidate = await repo.to_candidate_dict(job)
        candidate["budget_label"] = describe_budget(
            candidate.get("budget_min"),
            candidate.get("budget_max"),
            candidate.get("enrichment"),
        )
        items.append(JobOut(**candidate).model_dump(mode="json"))
    next_cursor = items[-1]["id"] if items else None
    result = {
        "total": total,
        "items": items,
        "next_cursor": next_cursor,
        "cursor": cursor,
        "offset": offset if cursor is None else None,
    }

    if redis_client:
        try:
            await redis_client.setex(cache_key, 60, json.dumps(result))
        except Exception as e:
            import logging

            logging.getLogger(__name__).debug("Cache storage failed: %s", e)

    return result


SEO_SKILL_CATALOG: dict[str, dict[str, Any]] = {
    "python": {
        "slug": "python",
        "label": "Python",
        "headline": "Remote Python Freelance & Contract Jobs",
        "description": "Verified Python backend, automation, data, and AI contract opportunities from direct client postings and company boards.",
        "keywords": ("python", "django", "flask", "fastapi", "pydantic", "celery"),
    },
    "react": {
        "slug": "react",
        "label": "React",
        "headline": "Remote React & Frontend Contract Jobs",
        "description": "Live React, Next.js, and TypeScript contract roles sourced outside crowded bidding marketplaces.",
        "keywords": ("react", "reactjs", "react.js", "next.js", "nextjs", "frontend"),
    },
    "fastapi": {
        "slug": "fastapi",
        "label": "FastAPI",
        "headline": "FastAPI & Async Python Contract Opportunities",
        "description": "High-intent FastAPI, microservice, and API architecture freelance projects.",
        "keywords": ("fastapi", "starlette", "pydantic", "uvicorn", "python api"),
    },
    "typescript": {
        "slug": "typescript",
        "label": "TypeScript",
        "headline": "Remote TypeScript Freelance & Contract Roles",
        "description": "Full-stack and frontend TypeScript contract work from startups and direct hiring posts.",
        "keywords": ("typescript", "ts", "node.js", "nodejs", "nextjs", "react"),
    },
    "ai-ml": {
        "slug": "ai-ml",
        "label": "AI & LLM Engineering",
        "headline": "AI, LLM & Machine Learning Contract Jobs",
        "description": "Contract roles in LLM orchestration, RAG pipelines, agents, PyTorch, and applied AI.",
        "keywords": ("ai", "llm", "machine learning", "openai", "langchain", "rag", "pytorch", "ml"),
    },
    "devops": {
        "slug": "devops",
        "label": "DevOps & Cloud",
        "headline": "DevOps, Kubernetes & Cloud Infrastructure Contracts",
        "description": "Fractional DevOps, AWS/GCP, Terraform, Docker, and CI/CD consulting engagements.",
        "keywords": ("devops", "kubernetes", "k8s", "terraform", "aws", "gcp", "docker", "sre"),
    },
    "golang": {
        "slug": "golang",
        "label": "Go (Golang)",
        "headline": "Remote Golang Backend & Systems Contract Jobs",
        "description": "High-performance Go backend, distributed systems, and cloud-native freelance roles.",
        "keywords": ("golang", "go ", "goroutines", "grpc"),
    },
    "nodejs": {
        "slug": "nodejs",
        "label": "Node.js",
        "headline": "Remote Node.js Backend & Full-Stack Contracts",
        "description": "Contract Node.js, Express, NestJS, and GraphQL engineering opportunities.",
        "keywords": ("node.js", "nodejs", "nestjs", "express", "backend"),
    },
}

_SKILL_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,38}[a-z0-9]?$")


def _job_haystack(job: Any) -> str:
    enrichment = job.enrichment if isinstance(getattr(job, "enrichment", None), dict) else {}
    skills = enrichment.get("skills") or []
    tags = job.tags if isinstance(getattr(job, "tags", None), list) else []
    return " ".join(
        [
            str(getattr(job, "title", "") or ""),
            str(getattr(job, "description", "") or ""),
            " ".join(str(t) for t in tags),
            " ".join(str(s) for s in skills),
        ]
    ).lower()


def _matches_keywords(haystack: str, keywords: tuple[str, ...]) -> bool:
    return any(kw in haystack for kw in keywords)


def _anonymize_company(company: str | None) -> str:
    if not company or not company.strip():
        return "Verified Direct Client"
    clean = company.strip()
    if len(clean) <= 3:
        return "Verified Client"
    return f"{clean[:2]}••• ({clean.split()[0][:1]}*)"


def _strip_raw_markdown(text: str) -> str:
    if not text:
        return ""
    from backend.application.services.listing_presentation import strip_markdown_noise

    return strip_markdown_noise(text)


def _to_public_teaser(candidate_dict: dict[str, Any]) -> dict[str, Any]:
    from backend.application.services.budget_parser import describe_budget

    budget_label = describe_budget(
        candidate_dict.get("budget_min"),
        candidate_dict.get("budget_max"),
        candidate_dict.get("enrichment"),
    )
    raw_excerpt = candidate_dict.get("description_excerpt") or candidate_dict.get("description") or ""
    return {
        "id": candidate_dict["id"],
        "title": candidate_dict["title"],
        "company_masked": _anonymize_company(candidate_dict.get("company")),
        "location": candidate_dict.get("location") or "Remote",
        "source_name": candidate_dict["source_name"],
        "source_attribution": candidate_dict.get("source_attribution") or candidate_dict["source_name"],
        "tags": (candidate_dict.get("tags") or [])[:6],
        "budget_label": budget_label,
        "posted_at": candidate_dict.get("posted_at") or candidate_dict.get("created_at"),
        "description_excerpt": _strip_raw_markdown(raw_excerpt)[:220],
    }


@router.get("/directory", response_model=dict)
async def list_seo_directory(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    """Public programmatic SEO directory index with per-skill counts and recent teasers."""
    repo = SQLAlchemyJobRepository(session)
    jobs = await repo.list_recent(limit=250)
    active_jobs = [j for j in jobs if not j.is_expired and not _is_listing_noise(j)]

    haystacks = [(j, _job_haystack(j)) for j in active_jobs]
    categories: list[dict[str, Any]] = []
    for slug, meta in SEO_SKILL_CATALOG.items():
        kws = tuple(k.lower() for k in meta["keywords"])
        count = sum(1 for _, h in haystacks if _matches_keywords(h, kws))
        categories.append(
            {
                "slug": slug,
                "label": meta["label"],
                "headline": meta["headline"],
                "description": meta["description"],
                "job_count": count,
            }
        )

    recent_teasers: list[dict[str, Any]] = []
    for job in active_jobs[:12]:
        c_dict = await repo.to_candidate_dict(job)
        recent_teasers.append(_to_public_teaser(c_dict))

    return {
        "total_active": len(active_jobs),
        "categories": categories,
        "recent": recent_teasers,
    }


@router.get("/directory/{skill_slug}", response_model=dict)
async def get_seo_skill_directory(
    skill_slug: str,
    session: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(24, ge=1, le=60),
) -> dict[str, Any]:
    """Public programmatic SEO landing data for a specific skill slug."""
    normalized = skill_slug.strip().lower()
    if not _SKILL_SLUG_RE.match(normalized):
        raise HTTPException(status_code=400, detail="Invalid skill slug")

    meta = SEO_SKILL_CATALOG.get(normalized)
    if meta is None:
        term = normalized.replace("-", " ")
        label = term.title()
        meta = {
            "slug": normalized,
            "label": label,
            "headline": f"Remote {label} Freelance & Contract Jobs",
            "description": f"Curated {label} freelance and contract opportunities from direct clients and remote boards.",
            "keywords": (term, normalized),
        }

    repo = SQLAlchemyJobRepository(session)
    jobs = await repo.list_recent(limit=300)
    active_jobs = [j for j in jobs if not j.is_expired and not _is_listing_noise(j)]
    kws = tuple(k.lower() for k in meta["keywords"])

    matched_jobs = [j for j in active_jobs if _matches_keywords(_job_haystack(j), kws)]
    teasers: list[dict[str, Any]] = []
    for job in matched_jobs[:limit]:
        c_dict = await repo.to_candidate_dict(job)
        teasers.append(_to_public_teaser(c_dict))

    return {
        "slug": meta["slug"],
        "label": meta["label"],
        "headline": meta["headline"],
        "description": meta["description"],
        "total_matched": len(matched_jobs),
        "items": teasers,
        "related_skills": [
            {"slug": s, "label": m["label"]}
            for s, m in SEO_SKILL_CATALOG.items()
            if s != normalized
        ][:6],
    }


@router.get("/{job_id}", response_model=JobOut)
async def get_job(
    job_id: int,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> JobOut:
    repo = SQLAlchemyJobRepository(session)
    job = await repo.get_by_id(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobOut(**(await repo.to_candidate_dict(job)))


@router.post("/ingest")
async def ingest_job(
    payload: JobIngestionRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(rate_limit_api)],
) -> dict[str, object]:
    service = JobIngestionService(session)
    candidate = JobCandidate(
        source_name=payload.source_name,
        source_id=payload.source_id,
        title=payload.title,
        description=payload.description,
        url=payload.url,
        company=payload.company,
        budget_min=payload.budget_min,
        budget_max=payload.budget_max,
        posted_at=payload.posted_at,
        metadata={"location": payload.location, "tags": payload.tags},
    )
    return await service.ingest(candidate, location=payload.location, tags=payload.tags)


@router.post("/scrape")
async def scrape_jobs(
    payload: ScrapeRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(rate_limit_api)],
) -> dict[str, object]:
    if not current_user.is_verified:
        raise HTTPException(
            status_code=403,
            detail={
                "message": "Verify your email before scraping. Check your inbox or use /auth/resend-verification.",
                "code": "email_verification_required",
                "verify_path": "/auth/verify",
            },
        )
    restricted = blocked_restricted_sources(payload.sources)
    if restricted:
        raise HTTPException(
            status_code=403,
            detail={
                "message": (
                    "These sources are excluded from the commercial product until "
                    "written licensing/permission is secured."
                ),
                "restricted_sources": restricted,
                "allowed_free": list(COMMERCIAL_FREE_SOURCES),
                "allowed_pro": list(COMMERCIAL_PRO_SOURCES),
            },
        )
    limits = limits_for_user(current_user)
    allowed_sources = filter_sources_for_user(current_user, payload.sources)
    blocked = [source for source in payload.sources if source not in allowed_sources]
    if blocked:
        raise HTTPException(
            status_code=402,
            detail={
                "message": "Pro sources require an active Pro plan.",
                "blocked_sources": blocked,
                "upgrade": "/pricing",
            },
        )
    user_id = str(getattr(current_user, "id", None) or "anonymous")
    used_today = await daily_scrape_quota.check_and_consume(user_id, limits)
    remaining = max(0, limits.daily_scrape_runs - used_today)
    limit = min(payload.limit, limits.scrape_limit)

    import os
    import sys

    project_root = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "..", "..")
    )
    if project_root not in sys.path:
        sys.path.insert(0, project_root)

    use_background = False
    if payload.background:
        try:
            from workers.availability import celery_workers_online

            use_background = celery_workers_online()
        except (RuntimeError, OSError, TimeoutError, ValueError) as exc:
            logger.warning(
                "Celery availability check failed; using sync scrape: %s", exc
            )
            use_background = False

    if use_background:
        try:
            from workers.jobs.tasks import scrape_jobs_task

            task = scrape_jobs_task.delay(
                sources=allowed_sources,
                limit=limit,
                notify_matches=payload.notify_matches,
                query=payload.query,
            )
            return {
                "status": "queued",
                "task_id": task.id,
                "message": "Scrape queued on a Celery worker.",
                "plan": limits.name,
                "scrape_limit": limits.scrape_limit,
                "daily_scrape_runs": limits.daily_scrape_runs,
                "daily_scrape_used": used_today,
                "daily_scrape_remaining": remaining,
                "total_fetched": 0,
                "total_ingested": 0,
                "total_merged": 0,
                "total_skipped": 0,
                "alerts_sent": 0,
                "sources": {},
            }
        except (RuntimeError, OSError, TimeoutError, ValueError) as exc:
            logger.warning(
                "Celery scrape enqueue failed; falling back to sync: %s", exc
            )

    service = ScrapeService(session)
    summary = await service.run(
        allowed_sources,
        limit=limit,
        notify_matches=payload.notify_matches,
        query=payload.query,
    )
    return {
        "status": "completed",
        "task_id": None,
        "message": "Scrape completed.",
        "plan": limits.name,
        "scrape_limit": limits.scrape_limit,
        "daily_scrape_runs": limits.daily_scrape_runs,
        "daily_scrape_used": used_today,
        "daily_scrape_remaining": remaining,
        **summary,
    }


@router.post("/{job_id}/proposal-draft")
async def proposal_draft(
    job_id: int,
    session: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(rate_limit_api)],
    kind: str = Query("initial", pattern="^(initial|followup)$"),
) -> dict[str, object]:
    repo = SQLAlchemyJobRepository(session)
    job = await repo.get_by_id(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    prefs_result = await session.execute(
        select(UserPreferences).where(UserPreferences.user_id == current_user.id)
    )
    prefs = prefs_result.scalar_one_or_none()
    if prefs is None:
        prefs = UserPreferences(
            user_id=current_user.id,
            keywords=["python", "fastapi", "react"],
            exclude_keywords=[],
            sources=[],
            notification_channels=["email"],
            match_threshold=0.35,
            digest_mode=False,
            alert_email=current_user.email,
        )
    try:
        return await ProposalDraftService().draft(
            user=current_user, preferences=prefs, job=job, kind=kind
        )
    except Exception as err:
        logger.exception("Proposal draft generation error for job %s: %s", job_id, err)
        service = ProposalDraftService()
        template_fields = service._template_form_fields(
            user=current_user, preferences=prefs, job=job
        )
        followup_pitch = service._template_followup_pitch(user=current_user, job=job)
        initial_pitch = str(template_fields.get("proposal") or "")
        draft_text = followup_pitch if kind == "followup" else initial_pitch
        apply_email = extract_apply_email(job)
        return {
            "job_id": job.id,
            "title": job.title,
            "source_name": job.source_name,
            "source_url": job.url,
            "apply_email": apply_email,
            "email_subject": f"Following up: {job.title}" if kind == "followup" else f"Contract inquiry: {job.title}",
            "provider": "template",
            "kind": kind,
            "draft": draft_text,
            "initial_draft": initial_pitch,
            "followup_draft": followup_pitch,
            "outreach_links": {
                "initial": build_outreach_links(
                    apply_email, f"Contract inquiry: {job.title}", initial_pitch
                ),
                "followup": build_outreach_links(
                    apply_email, f"Following up: {job.title}", followup_pitch
                ),
            },
            "form_fields": template_fields,
            "disclaimer": (
                "Review and customize before sending. Signal Desk never auto-applies or contacts clients on your behalf."
            ),
        }


@router.post("/{job_id}/apply")
async def apply_to_job(
    job_id: int,
    payload: ApplyRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(rate_limit_api)],
) -> dict[str, object]:
    repo = SQLAlchemyJobRepository(session)
    job = await repo.get_by_id(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    try:
        result = await ApplyService(session).submit(
            user=current_user,
            job=job,
            form_fields=payload.form_fields.model_dump(),
            confirm=payload.confirm,
        )
        await session.commit()
        return result
    except ApplyError as exc:
        await session.commit()
        status = 400
        if exc.code in {
            "submit_unsupported",
            "email_not_found",
            "email_not_configured",
        }:
            status = 422
        if exc.code in {"upwork_not_configured", "email_not_configured"}:
            status = 400
        raise HTTPException(
            status_code=status, detail={"code": exc.code, "message": str(exc)}
        ) from exc


@router.post("/detect-duplicate", response_model=DuplicateCheckResponse)
async def detect_duplicate(
    payload: JobIngestionRequest,
    session: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(rate_limit_api)],
) -> DuplicateCheckResponse:
    candidate = JobCandidate(
        source_name=payload.source_name,
        source_id=payload.source_id,
        title=payload.title,
        description=payload.description,
        url=payload.url,
        company=payload.company,
        budget_min=payload.budget_min,
        budget_max=payload.budget_max,
        posted_at=payload.posted_at,
    )
    repo = SQLAlchemyJobRepository(session)
    recent = await repo.list_recent(limit=150)
    best: DuplicateCheckResponse | None = None
    for job in recent:
        decision = duplicate_service.detect_duplicate(
            JobCandidate(
                source_name=job.source_name,
                source_id=job.source_id,
                title=job.title,
                description=job.description,
                url=job.url,
                company=job.company,
                budget_min=job.budget_min,
                budget_max=job.budget_max,
                posted_at=job.posted_at,
            ),
            candidate,
        )
        if decision.is_duplicate and (
            best is None or decision.confidence > best.confidence
        ):
            best = DuplicateCheckResponse(
                is_duplicate=True,
                confidence=decision.confidence,
                reasons=decision.reasons,
                matched_job_id=job.id,
            )
    if best:
        return best
    return DuplicateCheckResponse(
        is_duplicate=False, confidence=0.0, reasons=["no_match"], matched_job_id=None
    )


class ReportExpiredRequest(BaseModel):
    reason: str = Field(default="dead_link", max_length=128)


@router.post("/{job_id}/report-expired")
async def report_job_expired(
    job_id: int,
    session: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(rate_limit_api)],
    payload: ReportExpiredRequest | None = None,
) -> dict[str, Any]:
    reason = payload.reason if payload else "dead_link"
    user_id = str(getattr(current_user, "id", None) or "")
    from backend.application.services.job_expiration import JobExpirationService

    service = JobExpirationService(session)
    job = await service.report_expired(job_id=job_id, user_id=user_id, reason=reason)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    redis_client = await get_redis()
    if redis_client:
        try:
            keys = await redis_client.keys("jobs_cache:*")
            if keys:
                await redis_client.delete(*keys)
        except Exception as exc:
            logger.debug("Failed to flush redis cache: %s", exc)

    return {
        "status": "expired",
        "job_id": job.id,
        "is_expired": True,
        "expired_reason": job.expired_reason,
    }


@router.get("/{job_id}/health")
async def check_job_health(
    job_id: int,
    session: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(rate_limit_api)],
) -> dict[str, Any]:
    repo = SQLAlchemyJobRepository(session)
    job = await repo.get_by_id(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    from backend.application.services.job_expiration import JobExpirationService

    service = JobExpirationService(session)
    is_stale = service.is_stale_by_ttl(job)
    url_health = await service.check_url_health(job.url)
    return {
        "job_id": job.id,
        "url": job.url,
        "is_expired": bool(job.is_expired),
        "is_stale_by_ttl": is_stale,
        "url_health": url_health,
    }
