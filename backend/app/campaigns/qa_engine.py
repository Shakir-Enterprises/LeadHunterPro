"""Dynamic email quality assurance with 10-point evaluation.

Hard failures cause immediate rejection regardless of numerical score.
Soft criteria contribute to overall quality score.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.campaigns.hard_bounce import hard_bounce_target


@dataclass
class QAIssue:
    """A quality assurance finding."""
    category: str  # 'factual', 'format', 'tone', etc.
    severity: str  # 'hard', 'soft'
    message: str
    details: str = ""


@dataclass
class QAResult:
    """Complete QA evaluation result."""
    overall_score: int  # 0-100
    individual_scores: dict[str, int]
    issues: list[QAIssue] = field(default_factory=list)
    passed: bool = True

    def add_issue(self, category: str, severity: str, message: str, details: str = "") -> None:
        """Add a QA issue and check if it's a hard failure."""
        self.issues.append(QAIssue(category, severity, message, details))
        if severity == "hard":
            self.passed = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall_score": self.overall_score,
            "individual_scores": self.individual_scores,
            "issues": [i.__dict__ for i in self.issues],
            "passed": self.passed,
        }


class EmailQAEngine:
    """Evaluates email quality against 10 criteria."""

    # Hard failure thresholds
    MIN_WORDS = 70
    MAX_WORDS = 100
    MIN_SUBJECT_WORDS = 4
    MAX_SUBJECT_WORDS = 7

    # Banned phrases that indicate generic spam
    BANNED_PHRASES = [
        "i hope this finds you well",
        "game-changer",
        "cutting-edge",
        "reach out",
        "can you tell us",
        "is serving",
        "leading",
        "premier",
        "revolutionary",
        "amazing",
        "boost your business",
        "grow your revenue",
        "scale your operations",
        "drastically improve",
        "guaranteed results",
    ]

    # Generic email domains that should be excluded
    GENERIC_DOMAINS = {
        "gmail.com", "yahoo.com", "hotmail.com", "outlook.com",
        "live.com", "aol.com", "protonmail.com", "icloud.com"
    }

    def __init__(self, verified_facts: list[str], source_evidence: dict[str, bool]):
        """
        Initialize QA engine.

        Args:
            verified_facts: List of verified fact strings used in email
            source_evidence: Dict mapping fact strings to whether they're verified
        """
        self.verified_facts = verified_facts
        self.source_evidence = source_evidence

    def _check_factual_accuracy(self, body: str, subject: str) -> tuple[int, list[QAIssue]]:
        """Check if claims are supported by verified facts."""
        issues = []
        score = 100

        # Extract claims from email body
        body_lower = body.lower()

        for fact in self.verified_facts:
            fact_lower = fact.lower()
            if fact_lower not in body_lower:
                continue
            # Check if this fact is in verified list
            if fact not in self.source_evidence or not self.source_evidence.get(fact, False):
                score -= 15
                issues.append(QAIssue(
                    category="factual",
                    severity="hard",
                    message="Claim used without verified source",
                    details=f"Fact not in verified list: {fact[:60]}..."
                ))

        return max(0, score), issues

    def _check_source_support(self, body: str) -> tuple[int, list[QAIssue]]:
        """Verify email references actual verified facts."""
        issues = []
        score = 100

        # Count how many verified facts are actually used
        used_count = 0
        body_lower = body.lower()

        for fact in self.verified_facts:
            if fact.lower() in body_lower:
                used_count += 1

        if self.verified_facts and used_count == 0:
            score -= 50
            issues.append(QAIssue(
                category="source",
                severity="hard",
                message="No verified facts used in email",
                details="Email is not personalized with research"
            ))

        return max(0, score), issues

    def _check_company_relevance(self, body: str, company_name: str) -> tuple[int, list[QAIssue]]:
        """Check if email references relevant company information."""
        issues = []
        score = 100

        if company_name:
            company_lower = company_name.lower()
            body_lower = body.lower()

            # Check if company name is mentioned
            if company_lower not in body_lower:
                # This is actually okay - we're using facts about the company,
                # not necessarily mentioning the name directly

                # Check for related terms that might indicate relevance
                found_relevant = False
                for phrase in ["estimation", "estimating", "construction", "contractor"]:
                    if phrase in body_lower:
                        found_relevant = True
                        break

                if not found_relevant:
                    score -= 10
                    issues.append(QAIssue(
                        category="relevance",
                        severity="soft",
                        message="No industry-relevant content detected",
                        details="Email should reference construction/estimation context"
                    ))

        return max(0, score), issues

    def _check_personalization_quality(self, body: str) -> tuple[int, list[QAIssue]]:
        """Evaluate personalization depth."""
        issues = []
        score = 100

        # Check for first-person singular (should be first-person plural or third)
        first_person_singular = len(re.findall(r'\b(i\s|my|me)\b', body.lower()))
        if first_person_singular > 3:
            score -= 15
            issues.append(QAIssue(
                category="tone",
                severity="soft",
                message="Too much first-person singular",
                details=f"Found {first_person_singular} instances of 'I/my/me'"
            ))

        # Check for multiple short paragraphs (good for readability)
        paragraphs = [p.strip() for p in body.split('\n\n') if p.strip()]
        if len(paragraphs) < 3 or len(paragraphs) > 5:
            score -= 10
            issues.append(QAIssue(
                category="format",
                severity="soft",
                message="Paragraph count outside optimal range",
                details=f"Found {len(paragraphs)} paragraphs (recommended 3-4)"
            ))

        return max(0, score), issues

    def _check_natural_language(self, body: str) -> tuple[int, list[QAIssue]]:
        """Evaluate natural language quality."""
        issues = []
        score = 100

        # Check for banned phrases
        body_lower = body.lower()
        found_banned = []
        for phrase in self.BANNED_PHRASES:
            if phrase in body_lower:
                found_banned.append(phrase)
                score -= 10

        if found_banned:
            issues.append(QAIssue(
                category="tone",
                severity="hard",
                message="Banned phrase detected",
                details=f"Found: {', '.join(found_banned[:3])}"
            ))

        return max(0, score), issues

    def _check_professional_tone(self, body: str) -> tuple[int, list[QAIssue]]:
        """Evaluate professional tone."""
        issues = []
        score = 100

        # Check for exclamation points (too many = unprofessional)
        exclamation_count = body.count('!')
        if exclamation_count > 2:
            score -= 15
            issues.append(QAIssue(
                category="tone",
                severity="soft",
                message="Too many exclamation points",
                details=f"Found {exclamation_count} (recommended ≤2)"
            ))

        # Check for excessive ALL CAPS words
        cap_words = re.findall(r'\b[A-Z]{3,}\b', body)
        if len(cap_words) > 2:
            score -= 10
            issues.append(QAIssue(
                category="tone",
                severity="soft",
                message="Excessive capitalization",
                details=f"Found {len(cap_words)} ALL CAPS words"
            ))

        return max(0, score), issues

    def _check_service_relevance(self, body: str) -> tuple[int, list[QAIssue]]:
        """Check if email references estimation services."""
        issues = []
        score = 100

        # Check for estimation-related terms
        service_terms = [
            "estimating", "estimate", "takeoff", "quantity takeoff",
            "cost estimate", "construction estimating"
        ]
        body_lower = body.lower()
        found_terms = [t for t in service_terms if t in body_lower]

        if len(found_terms) < 1:
            score -= 20
            issues.append(QAIssue(
                category="relevance",
                severity="hard",
                message="No service relevance detected",
                details="Email should mention estimating/takeoff services"
            ))
        elif len(found_terms) > 3:
            score -= 5  # Slight penalty for overuse
            issues.append(QAIssue(
                category="relevance",
                severity="soft",
                message="Service terms appear excessive",
                details=f"Found {len(found_terms)} estimation-related terms"
            ))

        return max(0, score), issues

    def _check_cta_quality(self, body: str) -> tuple[int, list[QAIssue]]:
        """Evaluate call-to-action quality."""
        issues = []
        score = 100

        # Check for question at end (low-friction CTA)
        body_stripped = body.rstrip()
        if not body_stripped.endswith('?'):
            score -= 20
            issues.append(QAIssue(
                category="cta",
                severity="hard",
                message="Email doesn't end with a question",
                details="Low-friction CTAs should be questions"
            ))

        # Check for call-to-action phrases
        cta_phrases = [
            "would you be open to", "can we discuss", "would it be helpful",
            "are you open to", "have you considered"
        ]
        body_lower = body.lower()
        has_cta = any(p in body_lower for p in cta_phrases)

        if not has_cta:
            score -= 15
            issues.append(QAIssue(
                category="cta",
                severity="soft",
                message="No clear low-friction CTA detected",
                details="Email should include soft-call-to-action phrasing"
            ))

        return max(0, score), issues

    def _check_word_count(self, body: str) -> tuple[int, list[QAIssue]]:
        """Validate word count is in acceptable range."""
        issues = []
        score = 100

        # Count words
        words = body.split()
        word_count = len(words)

        if word_count < self.MIN_WORDS:
            score -= 50
            issues.append(QAIssue(
                category="format",
                severity="hard",
                message=f"Word count below minimum ({word_count} < {self.MIN_WORDS})",
                details="Emails should be 70-100 words"
            ))
        elif word_count > self.MAX_WORDS:
            score -= 30
            issues.append(QAIssue(
                category="format",
                severity="soft",
                message=f"Word count above recommended ({word_count} > {self.MAX_WORDS})",
                details="Emails should be 70-100 words"
            ))

        return max(0, score), issues

    def _check_subject_quality(self, subject: str) -> tuple[int, list[QAIssue]]:
        """Evaluate subject line quality."""
        issues = []
        score = 100

        # Check word count
        words = subject.split()
        word_count = len(words)

        if word_count < self.MIN_SUBJECT_WORDS:
            score -= 10
            issues.append(QAIssue(
                category="format",
                severity="soft",
                message=f"Subject too short ({word_count} words)",
                details=f"Recommended: {self.MIN_SUBJECT_WORDS}-{self.MAX_SUBJECT_WORDS} words"
            ))
        elif word_count > self.MAX_SUBJECT_WORDS:
            score -= 5
            issues.append(QAIssue(
                category="format",
                severity="soft",
                message=f"Subject too long ({word_count} words)",
                details=f"Recommended: {self.MIN_SUBJECT_WORDS}-{self.MAX_SUBJECT_WORDS} words"
            ))

        # Check for subject line red flags
        subject_lower = subject.lower()
        if subject_lower.startswith("re:"):
            score -= 5
            issues.append(QAIssue(
                category="tone",
                severity="soft",
                message="Subject starts with 'Re:'",
                details="First emails shouldn't have reply prefixes"
            ))

        return max(0, score), issues

    def evaluate(
        self,
        body: str,
        subject: str,
        *,
        company_name: str = "",
        recipient_email: str = ""
    ) -> QAResult:
        """
        Evaluate email quality.

        Args:
            body: Email body text
            subject: Email subject line
            company_name: Recipient company name
            recipient_email: Recipient email address

        Returns:
            QAResult with scores and issues
        """
        all_issues: list[QAIssue] = []
        scores: dict[str, int] = {}

        # HARD FAILURES (immediate rejection)

        # Check for generic email domains
        if recipient_email:
            domain = recipient_email.split("@")[-1].lower() if "@" in recipient_email else ""
            if domain in self.GENERIC_DOMAINS:
                return QAResult(
                    overall_score=0,
                    individual_scores={},
                    issues=[QAIssue(
                        category="recipient",
                        severity="hard",
                        message=f"Generic email domain blocked",
                        details=f"{recipient_email} uses a personal email service"
                    )],
                    passed=False
                )

        # Check word count (hard failure)
        word_score, word_issues = self._check_word_count(body)
        all_issues.extend(word_issues)
        scores["word_count"] = word_score

        if not word_issues:
            # Only continue with other checks if word count passes

            # 1. Factual accuracy
            factual_score, factual_issues = self._check_factual_accuracy(body, subject)
            all_issues.extend(factual_issues)
            scores["factual_accuracy"] = factual_score

            # 2. Source support
            source_score, source_issues = self._check_source_support(body)
            all_issues.extend(source_issues)
            scores["source_support"] = source_score

            # 3. Company relevance
            relevance_score, relevance_issues = self._check_company_relevance(body, company_name)
            all_issues.extend(relevance_issues)
            scores["company_relevance"] = relevance_score

            # 4. Personalization quality
            personalization_score, personalization_issues = self._check_personalization_quality(body)
            all_issues.extend(personalization_issues)
            scores["personalization_quality"] = personalization_score

            # 5. Natural language
            natural_score, natural_issues = self._check_natural_language(body)
            all_issues.extend(natural_issues)
            scores["natural_language"] = natural_score

            # 6. Professional tone
            tone_score, tone_issues = self._check_professional_tone(body)
            all_issues.extend(tone_issues)
            scores["professional_tone"] = tone_score

            # 7. Service relevance
            service_score, service_issues = self._check_service_relevance(body)
            all_issues.extend(service_issues)
            scores["service_relevance"] = service_score

            # 8. CTA quality
            cta_score, cta_issues = self._check_cta_quality(body)
            all_issues.extend(cta_issues)
            scores["cta_quality"] = cta_score

        # 9. Subject quality (check anyway)
        subject_score, subject_issues = self._check_subject_quality(subject)
        all_issues.extend(subject_issues)
        scores["subject_quality"] = subject_score

        # Calculate overall score
        if scores:
            # Weight harder criteria more
            weighted_scores = {
                "factual_accuracy": scores.get("factual_accuracy", 0) * 1.5,
                "source_support": scores.get("source_support", 0) * 1.3,
                "service_relevance": scores.get("service_relevance", 0) * 1.2,
                "cta_quality": scores.get("cta_quality", 0) * 1.1,
                "word_count": scores.get("word_count", 0) * 1.0,
                "natural_language": scores.get("natural_language", 0) * 1.0,
                "professional_tone": scores.get("professional_tone", 0) * 0.9,
                "company_relevance": scores.get("company_relevance", 0) * 0.8,
                "personalization_quality": scores.get("personalization_quality", 0) * 0.8,
                "subject_quality": scores.get("subject_quality", 0) * 0.7,
            }
            weighted_sum = sum(weighted_scores.values())
            total_weight = 1.5 + 1.3 + 1.2 + 1.1 + 1.0 + 1.0 + 0.9 + 0.8 + 0.8 + 0.7

            # Normalize to 0-100
            normalized = (weighted_sum / total_weight) * 100
            overall_score = int(min(100, max(0, normalized)))
        else:
            overall_score = 0

        # Hard failures override numerical score
        has_hard_failures = any(i.severity == "hard" for i in all_issues)

        return QAResult(
            overall_score=overall_score,
            individual_scores=scores,
            issues=all_issues,
            passed=not has_hard_failures
        )
