"""
Persist an AuditContext into the SQLAlchemy database.

Upserts the project row, inserts a new audit row, and writes one
SEOIssue row per issue plus one SEOKeyword row per top query.
"""

from __future__ import annotations

import logging
import asyncio
import uuid
from datetime import datetime
from typing import Any, Dict

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from ..befund_arten import art_von
from ..core.audit_context import AuditContext
from .database import db
from .models import SEOAudit, SEOIntel, SEOIssue, SEOKeyword, SEOProject

logger = logging.getLogger(__name__)


async def persist_audit(ctx: AuditContext) -> str:
    """Write an audit + all its issues/keywords to the DB. Returns audit UUID."""
    audit_uuid = str(uuid.uuid4())
    for attempt in range(4):
        try:
            return await _persist_once(ctx, audit_uuid)
        except OperationalError as exc:
            # Only retry the rolled-back DB transaction, never crawl/apply/API calls.
            if (
                not any(
                    x in str(exc.orig).lower()
                    for x in ("database is locked", "database table is locked")
                )
                or attempt == 3
            ):
                raise
            logger.warning(
                "Audit-Speicherung wartet auf Datenbanksperre (Versuch %s)", attempt + 1
            )
            await asyncio.sleep((0.25, 0.75, 1.5)[attempt])


async def _persist_once(ctx: AuditContext, audit_uuid: str) -> str:
    await db.initialize()

    async with db.get_session() as session:
        # 1. upsert SEOProject row
        existing = await session.scalar(
            select(SEOProject).where(SEOProject.id == ctx.project_id)
        )
        if existing is None:
            existing = SEOProject(
                id=ctx.project_id,
                tenant_id=ctx.project_config.tenant_id,
                domain=ctx.project_config.domain,
                name=ctx.project_config.name,
                adapter_type=ctx.project_config.adapter_type,
                adapter_config=_jsonify(ctx.project_config.adapter_config),
                enabled=ctx.project_config.enabled,
                schedule_cron=ctx.project_config.schedule_cron,
                enabled_sources=list(ctx.project_config.enabled_sources or []),
                source_config=_jsonify(ctx.project_config.source_config),
                notify_channels=list(ctx.project_config.notify_channels or []),
                notify_config=_jsonify(ctx.project_config.notify_config),
            )
            session.add(existing)
        existing.last_run_at = ctx.completed_at
        existing.seo_score = ctx.score

        # 2. insert SEOAudit row
        kw_result = ctx.agent_results.get("keyword")
        kw_metrics = getattr(kw_result, "metrics", {}) if kw_result else {}

        analyzer_result = ctx.agent_results.get("analyzer")
        analyzer_metrics = (
            getattr(analyzer_result, "metrics", {}) if analyzer_result else {}
        )

        from ..betriebssicherheit import bild_delta

        vorher = await session.scalar(
            select(SEOAudit.analytics_data)
            .where(SEOAudit.project_id == ctx.project_id)
            .order_by(SEOAudit.started_at.desc())
            .limit(1)
        )
        bilder_delta = bild_delta(
            vorher.get("image_inventory") if isinstance(vorher, dict) else None,
            analyzer_metrics.get("image_inventory", []),
        )
        audit_row = SEOAudit(
            id=audit_uuid,
            project_id=ctx.project_id,
            tenant_id=ctx.project_config.tenant_id,
            started_at=ctx.started_at,
            completed_at=ctx.completed_at,
            duration_seconds=(
                int((ctx.completed_at - ctx.started_at).total_seconds())
                if ctx.completed_at
                else None
            ),
            status=ctx.status,
            total_pages=analyzer_metrics.get("pages_crawled"),
            total_keywords=kw_metrics.get("total_keywords"),
            issues_found=len(ctx.all_issues),
            score=ctx.score,
            gsc_clicks=kw_metrics.get("total_clicks"),
            gsc_impressions=kw_metrics.get("total_impressions"),
            gsc_ctr=kw_metrics.get("avg_ctr"),
            gsc_avg_position=kw_metrics.get("avg_position"),
            analytics_data=_jsonify(
                {
                    "top_queries": kw_metrics.get("top_queries", []),
                    "top_pages": kw_metrics.get("top_pages", []),
                    # GA4 wurde bis 18.09.2026 berechnet, aber nie gespeichert
                    **{k: v for k, v in kw_metrics.items() if k.startswith("ga4_")},
                    "pagespeed_status": analyzer_metrics.get("pagespeed_status"),
                    # Ohne Version ist ein Sprung der Laborwerte nicht deutbar
                    "lighthouse_version": analyzer_metrics.get("lighthouse_version"),
                    "lighthouse_performance": analyzer_metrics.get(
                        "lighthouse_performance"
                    ),
                    "lighthouse_seo": analyzer_metrics.get("lighthouse_seo"),
                    "image_inventory": analyzer_metrics.get("image_inventory", []),
                    "image_changes": bilder_delta,
                    "inspection_only": bool(getattr(ctx, "inspection_only", False)),
                    "image_inventory_truncated": analyzer_metrics.get(
                        "image_inventory_truncated", False
                    ),
                }
            ),
            log_output="\n".join(
                getattr(r, "log_output", "") for r in ctx.agent_results.values()
            ),
            errors=_jsonify(
                [
                    {"agent": name, "errors": getattr(r, "errors", [])}
                    for name, r in ctx.agent_results.items()
                    if getattr(r, "errors", [])
                ]
                + ([{"agent": "audit", "errors": [ctx.error]}] if ctx.error else [])
            ),
        )
        session.add(audit_row)

        # 3. insert issues — incl. apply tracking from ApplyAgent
        applied_fixes = list(getattr(ctx, "applied_fixes", []) or [])
        applied_index: Dict[str, Dict[str, Any]] = {}
        for af in applied_fixes:
            key = (
                f"{af.get('type', '')}::{af.get('url') or af.get('affected_url') or ''}"
            )
            applied_index[key] = af

        for issue in ctx.all_issues:
            issue_key = f"{issue.get('type', '')}::{issue.get('affected_url') or ''}"
            af = applied_index.get(issue_key)
            applied_at = None
            applied_by = None
            commit_hash = None
            fix_diff = None
            fix_error = None
            status = "open"
            if af:
                if af.get("success"):
                    status = "fixed"
                    if af.get("applied_at"):
                        try:
                            applied_at = datetime.fromisoformat(
                                af["applied_at"].rstrip("Z")
                            )
                        except Exception:
                            applied_at = datetime.utcnow()
                    applied_by = af.get("applied_by", "claude_auto")
                    commit_hash = (af.get("git_commit_hash") or "")[:64]
                    fix_diff = (af.get("fix_diff") or "")[:8000]
                else:
                    fix_error = (af.get("fix_error") or "")[:2000]

            session.add(
                SEOIssue(
                    id=str(uuid.uuid4()),
                    project_id=ctx.project_id,
                    audit_id=audit_uuid,
                    tenant_id=ctx.project_config.tenant_id,
                    category=issue.get("category", "other"),
                    type=issue.get("type", "unknown"),
                    severity=issue.get("severity", "low"),
                    priority=issue.get("priority", "low"),
                    status=status,
                    title=issue.get("title", "")[:255],
                    description=issue.get("description", ""),
                    affected_items=_jsonify(
                        {
                            "url": issue.get("affected_url"),
                            "keyword": issue.get("keyword"),
                            # fehler | empfehlung (befund_arten.py) — ohne neue Spalte
                            "art": issue.get("art") or art_von(issue.get("type")),
                        }
                    ),
                    count=1,
                    fix_suggestion=issue.get("fix_suggestion", ""),
                    estimated_impact=str(issue.get("estimated_impact", ""))[:255],
                    fix_applied_at=applied_at,
                    applied_by=applied_by,
                    git_commit_hash=commit_hash,
                    fix_diff=fix_diff,
                    fix_error=fix_error,
                )
            )

        # 4. insert keywords
        for kw in kw_metrics.get("top_queries", [])[:50]:
            session.add(
                SEOKeyword(
                    id=str(uuid.uuid4()),
                    project_id=ctx.project_id,
                    audit_id=audit_uuid,
                    tenant_id=ctx.project_config.tenant_id,
                    query=(kw.get("query") or "")[:255],
                    clicks=kw.get("clicks"),
                    impressions=kw.get("impressions"),
                    position=kw.get("position"),
                    ctr=((kw.get("clicks") or 0) / max(kw.get("impressions") or 1, 1)),
                    status="active",
                )
            )

        # 5. insert intel-data (Welle 3): Trends rising/top queries
        intel = getattr(ctx, "intel_bundle", None)
        if intel is not None and not intel.error:
            for r in intel.rising[:10]:
                session.add(
                    SEOIntel(
                        id=str(uuid.uuid4()),
                        project_id=ctx.project_id,
                        audit_id=audit_uuid,
                        source="google_trends",
                        type="rising_query",
                        query=r.query[:255],
                        score=float(min(r.growth_pct, 9999)),
                        metadata_json=_jsonify({"is_breakout": r.is_breakout}),
                    )
                )
            for q in intel.top[:10]:
                session.add(
                    SEOIntel(
                        id=str(uuid.uuid4()),
                        project_id=ctx.project_id,
                        audit_id=audit_uuid,
                        source="google_trends",
                        type="top_query",
                        query=str(q)[:255],
                    )
                )

    logger.info(f"Persisted audit {audit_uuid} with {len(ctx.all_issues)} issues")
    return audit_uuid


def _jsonify(value: Any) -> Any:
    """Coerce values into JSON-serialisable structures for the JSON column."""
    if value is None:
        return None
    if isinstance(value, dict):
        return {k: _jsonify(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonify(v) for v in value]
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)
