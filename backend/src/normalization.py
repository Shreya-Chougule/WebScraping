"""
Shared normalization utilities for ScrapeScout opportunity discovery.

Provides reusable, platform-agnostic helpers for:
- Budget & currency parsing (preserving undisclosed budgets without rejection)
- Technology / skill alias normalization
- Generic URL canonicalization (stripping tracking params, www, default ports)
- Market / geographic region normalization
"""

from dataclasses import dataclass
import re
from typing import Iterable, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


UNDISCLOSED_BUDGET_MARKERS = {
    "",
    "not specified",
    "unspecified",
    "undisclosed",
    "negotiable",
    "tbd",
    "to be discussed",
    "open",
    "n/a",
    "na",
    "none",
    "-",
}

CURRENCY_SYMBOL_MAP = {
    "$": "USD",
    "us$": "USD",
    "usd": "USD",
    "₹": "INR",
    "rs": "INR",
    "rs.": "INR",
    "inr": "INR",
    "£": "GBP",
    "gbp": "GBP",
    "€": "EUR",
    "eur": "EUR",
    "a$": "AUD",
    "aud": "AUD",
    "c$": "CAD",
    "cad": "CAD",
    "sgd": "SGD",
    "aed": "AED",
}

TECHNOLOGY_ALIASES: dict[str, str] = {
    "js": "JavaScript",
    "javascript": "JavaScript",
    "es6": "JavaScript",
    "ts": "TypeScript",
    "typescript": "TypeScript",
    "react": "React",
    "reactjs": "React",
    "react.js": "React",
    "next": "Next.js",
    "nextjs": "Next.js",
    "next.js": "Next.js",
    "vue": "Vue.js",
    "vuejs": "Vue.js",
    "vue.js": "Vue.js",
    "angular": "Angular",
    "angularjs": "Angular",
    "angular.js": "Angular",
    "node": "Node.js",
    "nodejs": "Node.js",
    "node.js": "Node.js",
    "express": "Express.js",
    "expressjs": "Express.js",
    "express.js": "Express.js",
    "python": "Python",
    "py": "Python",
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "go": "Go",
    "golang": "Go",
    "rust": "Rust",
    "java": "Java",
    "c++": "C++",
    "cpp": "C++",
    "c#": "C#",
    "csharp": "C#",
    "php": "PHP",
    "laravel": "Laravel",
    "wordpress": "WordPress",
    "shopify": "Shopify",
    "flutter": "Flutter",
    "dart": "Dart",
    "react native": "React Native",
    "react-native": "React Native",
    "swift": "Swift",
    "kotlin": "Kotlin",
    "android": "Android",
    "ios": "iOS",
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "mysql": "MySQL",
    "mongodb": "MongoDB",
    "mongo": "MongoDB",
    "redis": "Redis",
    "supabase": "Supabase",
    "firebase": "Firebase",
    "aws": "AWS",
    "gcp": "GCP",
    "azure": "Azure",
    "docker": "Docker",
    "k8s": "Kubernetes",
    "kubernetes": "Kubernetes",
    "ci/cd": "CI/CD",
    "cicd": "CI/CD",
    "pytorch": "PyTorch",
    "tensorflow": "TensorFlow",
    "langchain": "LangChain",
    "llm": "LLM",
    "llms": "LLM",
    "vectordb": "VectorDB",
    "vector db": "VectorDB",
    "vector database": "VectorDB",
    "pinecone": "Pinecone",
    "openai": "OpenAI",
    "ai": "AI",
    "ml": "Machine Learning",
    "machine learning": "Machine Learning",
    "solidity": "Solidity",
    "web3": "Web3",
    "web3.js": "Web3",
    "solana": "Solana",
    "evm": "EVM",
    "ethereum": "Ethereum",
    "smart contracts": "Smart Contracts",
    "smart contract": "Smart Contracts",
    "html": "HTML",
    "html5": "HTML",
    "css": "CSS",
    "css3": "CSS",
    "tailwind": "Tailwind CSS",
    "tailwind css": "Tailwind CSS",
    "tailwindcss": "Tailwind CSS",
    "graphql": "GraphQL",
    "rest api": "REST API",
    "restful api": "REST API",
}

TRACKING_QUERY_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "ref",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
}

MARKET_REGION_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("India", ("india", "pune", "mumbai", "bangalore", "bengaluru", "delhi", "hyderabad", "chennai", "kolkata", "noida", "gurgaon", "gurugram", "ahmedabad")),
    ("UK", ("united kingdom", "uk", "u.k.", "england", "london", "manchester", "scotland", "wales", "britain", "great britain")),
    ("US", ("united states", "usa", "u.s.a.", "u.s.", "us", "new york", "california", "san francisco", "texas", "seattle", "chicago", "boston", "florida")),
    ("Europe", ("germany", "france", "netherlands", "spain", "italy", "sweden", "switzerland", "ireland", "poland", "belgium", "austria", "portugal", "norway", "denmark", "finland", "europe", "eu")),
    ("Global / Remote", ("remote", "worldwide", "global", "anywhere", "international")),
]

_AMOUNT_PATTERN = re.compile(
    r"(?P<num>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(?P<suffix>[kKmM])?(?!\w)"
)


@dataclass(frozen=True)
class ParsedBudget:
    """Normalized representation of an opportunity budget."""

    raw: Optional[str]
    min_amount: Optional[float]
    max_amount: Optional[float]
    currency: Optional[str]
    pricing_type: Optional[str]
    is_undisclosed: bool

    def to_dict(self) -> dict:
        return {
            "raw": self.raw,
            "min_amount": self.min_amount,
            "max_amount": self.max_amount,
            "currency": self.currency,
            "pricing_type": self.pricing_type,
            "is_undisclosed": self.is_undisclosed,
        }


def _detect_currency(raw_text: str, explicit_currency: Optional[str]) -> Optional[str]:
    if isinstance(explicit_currency, str):
        cleaned = explicit_currency.strip().upper()
        if re.fullmatch(r"[A-Z]{3}", cleaned):
            return cleaned

    lower = raw_text.lower()
    if "₹" in raw_text or re.search(r"\b(?:inr|rs\.?)\b", lower):
        return "INR"
    if "£" in raw_text or re.search(r"\bgbp\b", lower):
        return "GBP"
    if "€" in raw_text or re.search(r"\beur\b", lower):
        return "EUR"
    if "a$" in lower or re.search(r"\baud\b", lower):
        return "AUD"
    if "c$" in lower or re.search(r"\bcad\b", lower):
        return "CAD"
    if "$" in raw_text or re.search(r"\busd\b", lower):
        return "USD"
    if re.search(r"\bsgd\b", lower):
        return "SGD"
    if re.search(r"\baed\b", lower):
        return "AED"
    return None


def _detect_pricing_type(raw_text: str, explicit_pricing_type: Optional[str]) -> Optional[str]:
    if isinstance(explicit_pricing_type, str) and explicit_pricing_type.strip():
        cleaned = explicit_pricing_type.strip()
        lower = cleaned.lower()
        if "hour" in lower or "/hr" in lower:
            return "Hourly"
        if "fixed" in lower:
            return "Fixed Price"
        return cleaned

    lower = raw_text.lower()
    if any(token in lower for token in ("/hr", "/hour", "per hour", "hourly", "hr rate")):
        return "Hourly"
    if any(token in lower for token in ("fixed", "lump sum", "flat rate")):
        return "Fixed Price"
    return None


def _parse_numeric_amounts(raw_text: str) -> list[float]:
    amounts: list[float] = []
    for match in _AMOUNT_PATTERN.finditer(raw_text):
        num_str = match.group("num").replace(",", "")
        try:
            value = float(num_str)
        except ValueError:
            continue

        suffix = (match.group("suffix") or "").lower()
        if suffix == "k":
            value *= 1_000.0
        elif suffix == "m":
            value *= 1_000_000.0

        if value >= 0:
            amounts.append(round(value, 2))
    return amounts


def parse_budget(
    budget: Optional[str],
    currency: Optional[str] = None,
    pricing_type: Optional[str] = None,
) -> ParsedBudget:
    """
    Parse a raw budget string into structured numeric bounds without
    rejecting undisclosed budgets.
    """
    raw = budget.strip() if isinstance(budget, str) else None
    normalized_currency = _detect_currency(raw or "", currency)
    normalized_pricing = _detect_pricing_type(raw or "", pricing_type)

    if not raw or raw.lower() in UNDISCLOSED_BUDGET_MARKERS:
        return ParsedBudget(
            raw=raw or None,
            min_amount=None,
            max_amount=None,
            currency=normalized_currency,
            pricing_type=normalized_pricing,
            is_undisclosed=True,
        )

    amounts = _parse_numeric_amounts(raw)
    if not amounts:
        return ParsedBudget(
            raw=raw,
            min_amount=None,
            max_amount=None,
            currency=normalized_currency,
            pricing_type=normalized_pricing,
            is_undisclosed=True,
        )

    if len(amounts) == 1:
        min_amount = max_amount = amounts[0]
    else:
        first_two = amounts[:2]
        min_amount = min(first_two)
        max_amount = max(first_two)

    return ParsedBudget(
        raw=raw,
        min_amount=min_amount,
        max_amount=max_amount,
        currency=normalized_currency,
        pricing_type=normalized_pricing,
        is_undisclosed=False,
    )


def normalize_technology(value: Optional[str]) -> Optional[str]:
    """Normalize a single technology/skill token using canonical aliases."""
    if not isinstance(value, str):
        return None

    cleaned = " ".join(value.strip().split())
    if not cleaned:
        return None

    alias_key = cleaned.lower()
    if alias_key in TECHNOLOGY_ALIASES:
        return TECHNOLOGY_ALIASES[alias_key]

    return cleaned


def normalize_technologies(technologies: Optional[Iterable[str]]) -> list[str]:
    """Normalize and case-insensitively deduplicate a sequence of skills."""
    if not technologies:
        return []

    normalized: list[str] = []
    seen: set[str] = set()

    for raw in technologies:
        tech = normalize_technology(raw)
        if not tech:
            continue
        key = tech.casefold()
        if key not in seen:
            seen.add(key)
            normalized.append(tech)

    return normalized


def canonicalize_generic_url(url: Optional[str]) -> Optional[str]:
    """
    Canonicalize an HTTP/HTTPS URL for cross-platform duplicate detection.

    - Rejects non-HTTP(S) schemes, whitespace, and embedded credentials.
    - Lowercases scheme and hostname.
    - Strips leading 'www.' and default ports (80/443).
    - Drops tracking query parameters (utm_*, ref, fbclid, gclid) and fragments.
    - Strips trailing slashes from non-root paths.
    """
    if not isinstance(url, str):
        return None

    raw = url.strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None

    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return None

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return None

    if not parts.hostname or parts.username is not None or parts.password is not None:
        return None

    if (scheme == "https" and port not in (None, 443)) or (
        scheme == "http" and port not in (None, 80)
    ):
        return None

    hostname = parts.hostname.lower()
    if hostname.startswith("www.") and len(hostname) > 4:
        hostname = hostname[4:]

    path = parts.path or ""
    if path != "/":
        path = path.rstrip("/")

    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_PARAMS
    ]
    filtered_query.sort(key=lambda item: (item[0].lower(), item[1]))
    query = urlencode(filtered_query)

    return urlunsplit((scheme, hostname, path, query, ""))


def normalize_market_region(location: Optional[str]) -> str:
    """Normalize a client or project location string into a market region."""
    if not isinstance(location, str) or not location.strip():
        return "Unknown"

    lower = f" {location.strip().lower()} "
    if location.strip().lower() in UNDISCLOSED_BUDGET_MARKERS:
        return "Unknown"

    for region, terms in MARKET_REGION_PATTERNS:
        for term in terms:
            pattern = r"(?<!\w)" + re.escape(term) + r"(?!\w)"
            if re.search(pattern, lower):
                return region

    return "Other"
