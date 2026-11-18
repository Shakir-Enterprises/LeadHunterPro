"""Shared constants for composition and QA validation.

This module ensures BANNED_PHRASES and word count thresholds are
consistent across compose_improved.py and independent_qa.py.
"""

# =============================================================================
# BANNED PHRASES
# =============================================================================

# Generic template language that makes emails sound AI-generated
# Must be identical in both compose_improved.py and independent_qa.py
BANNED_PHRASES = [
    "i came across",
    "a few interesting things",
    "i also saw that",
    "similar contractors in the area",
    "might be able to provide some useful insights",
    "i hope this finds you well",
    "game-changer",
    "cutting-edge",
    "reach out",
    "leading",
    "premier",
    "revolutionary",
    "we've reviewed",
    "we noticed",
    "similar contractors",
]

# =============================================================================
# WORD COUNT CONSTRAINTS
# =============================================================================

# Must be identical in both compose_improved.py and independent_qa.py
WORD_COUNT_MIN = 70
WORD_COUNT_MAX = 100

# =============================================================================
# SERVICE RELEVANCE KEYWORDS
# =============================================================================

SERVICE_TERMS = [
    "estimating", "estimate", "takeoff", "quantity takeoff",
    "cost estimate", "bid preparation", "preconstruction",
    "material takeoff", "bid", "pricing"
]

# =============================================================================
# KEYWORDS FOR FACT SELECTION (used only in compose_improved.py)
# =============================================================================

ESTIMATING_KEYWORDS = [
    "estimating", "estimate", "takeoff", "quantity takeoff",
    "cost estimate", "construction estimating", "bid", "bidding",
    "preconstruction", "material takeoff", "mtf", "qty takeoff"
]

CONSTRUCTION_KEYWORDS = [
    "contractor", "construction", "general contractor", "subcontractor",
    "concrete", "electrical", "hvac", "plumbing", "carpentry",
    "masonry", "excavating", "grading", "paving", "asphalt"
]

# =============================================================================
# STOPWORDS FOR FACT-GROUNDING
# =============================================================================

STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "must", "shall", "can", "need", "dare",
    "to", "of", "in", "for", "on", "with", "at", "by", "from", "as",
    "into", "through", "during", "before", "after", "above", "below",
    "that", "which", "who", "whom", "this", "these", "those", "it",
    "its", "and", "or", "but", "if", "because", "while", "although",
    "your", "you", "we", "our", "us", "they", "them", "their", "i",
    "my", "me", "at", "company", "business", "firm", "general",
}