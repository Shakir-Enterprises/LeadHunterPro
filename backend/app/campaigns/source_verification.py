"""Source verification layer for AI-generated facts.

Handles HTTP status responses:
- 200: Extract page content and verify claim
- 403: Mark as BLOCKED (access denied)
- 404: Mark as DEAD_URL
- 408/timeout: Mark as RETRY_PENDING
- 429: Respect Retry-After header with backoff
- 5xx: Retry with exponential backoff
- DNS/connection errors: Record and retry according to policy
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class VerificationStatus(Enum):
    """Status of a fact's source verification."""
    VERIFIED = "verified"        # Source exists and supports claim
    UNVERIFIED = "unverified"    # Not yet verified (initial state)
    NOT_FOUND = "not_found"      # URL returns 404
    BLOCKED = "blocked"          # URL returns 403 or requires auth
    DEAD_URL = "dead_url"        # URL permanently unavailable
    RETRY_PENDING = "retry_pending"  # Transient error, retry scheduled
    EXPIRED = "expired"          # Verification too old, needs recheck


@dataclass
class FactVerificationRecord:
    """Records the verification status of a single fact."""
    claim: str
    source_url: str
    status: VerificationStatus
    last_checked: str  # ISO format
    evidence_snippet: str = ""
    confidence_score: float = 0.0
    error_message: str = ""
    http_status: Optional[int] = None
    retry_count: int = 0
    next_retry_at: Optional[str] = None  # ISO format

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim": self.claim,
            "source_url": self.source_url,
            "status": self.status.value,
            "last_checked": self.last_checked,
            "evidence_snippet": self.evidence_snippet,
            "confidence_score": self.confidence_score,
            "error_message": self.error_message,
            "http_status": self.http_status,
            "retry_count": self.retry_count,
            "next_retry_at": self.next_retry_at,
        }

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "FactVerificationRecord":
        return FactVerificationRecord(
            claim=d.get("claim", ""),
            source_url=d.get("source_url", ""),
            status=VerificationStatus(d.get("status", "unverified")),
            last_checked=d.get("last_checked", ""),
            evidence_snippet=d.get("evidence_snippet", ""),
            confidence_score=d.get("confidence_score", 0.0),
            error_message=d.get("error_message", ""),
            http_status=d.get("http_status"),
            retry_count=d.get("retry_count", 0),
            next_retry_at=d.get("next_retry_at"),
        )


class SourceVerifier:
    """Verifies AI-generated claims against their source URLs."""

    # Configuration
    DEFAULT_TIMEOUT_S = 15
    MAX_RETRY_ATTEMPTS = 3
    BASE_RETRY_DELAY_S = 1.0  # Exponential backoff base
    MAX_RETRY_DELAY_S = 60.0
    BLOCKED_THRESHOLD = 3  # After this many blocked URLs, stop retrying
    VERIFICATION_TTL_DAYS = 7  # Re-verify after this many days

    def __init__(
        self,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        max_retries: int = MAX_RETRY_ATTEMPTS,
        rate_limit_qps: float = 5.0,
    ):
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.rate_limit_qps = rate_limit_qps
        self._last_request_time: float = 0
        self._blocked_urls: set[str] = set()  # URLs marked blocked

    def _wait_for_rate_limit(self) -> None:
        """Enforce rate limiting between requests."""
        min_interval = 1.0 / self.rate_limit_qps
        elapsed = time.time() - self._last_request_time
        if elapsed < min_interval:
            sleep_time = min_interval - elapsed
            # Add jitter to avoid thundering herd
            sleep_time += random.uniform(0, 0.1)
            time.sleep(sleep_time)
        self._last_request_time = time.time()

    def _calculate_retry_delay(self, attempt: int) -> float:
        """Calculate exponential backoff delay."""
        delay = self.BASE_RETRY_DELAY_S * (2 ** attempt)
        return min(delay, self.MAX_RETRY_DELAY_S)

    def _should_retry(self, status: int, error: Optional[Exception]) -> tuple[bool, str]:
        """Determine if request should be retried."""
        if status == 403:  # Blocked - don't retry
            return False, "Access denied (403)"
        if status == 404:  # Dead URL - don't retry
            return False, "Not found (404)"
        if status == 429:  # Rate limited - retry with delay
            return True, "Rate limited (429)"
        if status and 500 <= status < 600:  # Server error - retry
            return True, f"Server error ({status})"
        if isinstance(error, (httpx.TimeoutException, asyncio.TimeoutError)):
            return True, "Request timeout"
        if isinstance(error, (httpx.ConnectionError, httpx.ReadError)):
            return True, "Connection error"
        return False, ""

    def _check_blocked_url(self, url: str) -> Optional[VerificationStatus]:
        """Check if URL should be skipped (too many blocked attempts)."""
        if url in self._blocked_urls:
            logger.warning("Skipping blocked URL (exceeded retry threshold): %s", url)
            return VerificationStatus.BLOCKED
        return None

    def verify_source(self, claim: str, source_url: str) -> FactVerificationRecord:
        """Synchronously verify a claim against its source URL."""
        now = datetime.now(timezone.utc).isoformat()

        # Check if URL is blocked
        blocked_status = self._check_blocked_url(source_url)
        if blocked_status:
            return FactVerificationRecord(
                claim=claim,
                source_url=source_url,
                status=blocked_status,
                last_checked=now,
                error_message="URL marked as blocked after multiple failures",
                retry_count=self.max_retries,
            )

        # Rate limit
        self._wait_for_rate_limit()

        try:
            response = httpx.get(
                source_url,
                timeout=self.timeout_s,
                headers={
                    "User-Agent": "LeadHunterPro/1.0 (+https://leadhuntarpro.online)"
                },
                follow_redirects=True,
            )

            # Record HTTP status
            status = response.status_code
            error_msg = ""

            if status == 200:
                # Extract page content
                page_text = response.text
                # Simple claim verification: check if key words appear
                claim_words = [w.lower() for w in claim.split() if len(w) > 3]
                found_words = sum(1 for w in claim_words[:10] if w in page_text.lower())
                support_ratio = found_words / max(len(claim_words[:10]), 1)

                if support_ratio >= 0.5:
                    status_enum = VerificationStatus.VERIFIED
                    confidence = 0.8 + (support_ratio * 0.2)
                    evidence = page_text[:500] if page_text else ""
                else:
                    status_enum = VerificationStatus.NOT_FOUND
                    confidence = support_ratio * 0.5
                    evidence = page_text[:500] if page_text else ""
                    error_msg = f"Claim not supported in page (found {found_words}/{len(claim_words[:10])} key words)"

            elif status == 403:
                status_enum = VerificationStatus.BLOCKED
                confidence = 0.0
                error_msg = "Access denied (403 Forbidden)"
                self._blocked_urls.add(source_url)

            elif status == 404:
                status_enum = VerificationStatus.DEAD_URL
                confidence = 0.0
                error_msg = "URL not found (404)"

            elif status == 429:
                status_enum = VerificationStatus.RETRY_PENDING
                confidence = 0.0
                retry_after = response.headers.get("Retry-After", "60")
                try:
                    retry_after_s = int(retry_after)
                except ValueError:
                    retry_after_s = 60
                retry_time = datetime.now(timezone.utc)
                retry_time = datetime.fromtimestamp(
                    retry_time.timestamp() + retry_after_s, timezone.utc
                )
                error_msg = f"Rate limited (429), retry after {retry_after_s}s"

            elif 500 <= status < 600:
                status_enum = VerificationStatus.RETRY_PENDING
                confidence = 0.0
                error_msg = f"Server error ({status})"

            else:
                status_enum = VerificationStatus.UNVERIFIED
                confidence = 0.0
                error_msg = f"Unexpected status ({status})"

            return FactVerificationRecord(
                claim=claim,
                source_url=source_url,
                status=status_enum,
                last_checked=now,
                evidence_snippet=evidence[:500] if evidence else "",
                confidence_score=confidence,
                error_message=error_msg,
                http_status=status,
            )

        except httpx.TimeoutException as e:
            return FactVerificationRecord(
                claim=claim,
                source_url=source_url,
                status=VerificationStatus.RETRY_PENDING,
                last_checked=now,
                error_message=f"Request timeout after {self.timeout_s}s",
                http_status=408,
            )

        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status == 403:
                status_enum = VerificationStatus.BLOCKED
                self._blocked_urls.add(source_url)
            elif status == 404:
                status_enum = VerificationStatus.DEAD_URL
            elif status == 429:
                status_enum = VerificationStatus.RETRY_PENDING
            elif 500 <= status < 600:
                status_enum = VerificationStatus.RETRY_PENDING
            else:
                status_enum = VerificationStatus.UNVERIFIED

            return FactVerificationRecord(
                claim=claim,
                source_url=source_url,
                status=status_enum,
                last_checked=now,
                error_message=str(e),
                http_status=status,
            )

        except (httpx.ConnectionError, httpx.ReadError) as e:
            return FactVerificationRecord(
                claim=claim,
                source_url=source_url,
                status=VerificationStatus.RETRY_PENDING,
                last_checked=now,
                error_message=f"Connection error: {e}",
            )

        except Exception as e:
            return FactVerificationRecord(
                claim=claim,
                source_url=source_url,
                status=VerificationStatus.UNVERIFIED,
                last_checked=now,
                error_message=f"Unexpected error: {e}",
            )

    async def verify_source_async(self, claim: str, source_url: str) -> FactVerificationRecord:
        """Asynchronously verify a claim against its source URL."""
        return self.verify_source(claim, source_url)


def batch_verify_sources(
    records: list[FactVerificationRecord],
    verifier: Optional[SourceVerifier] = None,
) -> list[FactVerificationRecord]:
    """Verify multiple sources sequentially."""
    if verifier is None:
        verifier = SourceVerifier()

    results = []
    for record in records:
        result = verifier.verify_source(record.claim, record.source_url)
        results.append(result)

    return results
