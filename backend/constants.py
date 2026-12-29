# Confidence scoring (thresholds reserved for the beta scoring model — see scoring/confidence.py)
SCORE_MIN = 0.0
SCORE_MAX = 1.0
VERIFIED_THRESHOLD = 0.85
DISPUTED_THRESHOLD = 0.30

# Confidence model (Bayesian Beta — see scoring/confidence.py)
CONF_PRIOR_STRENGTH = 4.0  # κ: weight of the type prior vs. evidence
CONF_W_AUTHORITY = {  # source_type -> evidence weight
    "arxiv": 1.0,
    "doi": 1.0,
    "url": 0.6,
    "agent": 0.4,
}
CONF_W_AUTHORITY_DEFAULT = 0.4  # unknown/future source_type -> lowest tier
CONF_W_SUPPORT = 0.5  # one supporting claim
CONF_W_CONTRADICT = 0.5  # one contradicting claim
CONF_W_REVIEW = 3.0  # one reviewer verdict

# Stance similarity
STANCE_SIMILARITY_THRESHOLD = 0.75

# API defaults
QUERY_DEFAULT_LIMIT = 10
CLAIMS_DEFAULT_LIMIT = 20
CLAIM_MAX_LENGTH = 2000  # Neo4j indexes the text; an index key holds about 8 kB
QUERY_MAX_LENGTH = 2000
URL_MAX_LENGTH = 2000
TITLE_MAX_LENGTH = 1000

# Webhooks
WEBHOOK_TIMEOUT = 5.0
WEBHOOK_ATTEMPTS = 4
WEBHOOK_RETRY_BASE_SECONDS = 5  # doubles after each attempt
WEBHOOK_MAX_PENDING = 1000  # open deliveries in one process

# Background jobs
JOB_TIMEOUT_SECONDS = 600  # one attempt
JOB_LEASE_SECONDS = 120  # without a heartbeat for this time, the job is interrupted
JOB_HEARTBEAT_SECONDS = 30
JOB_MAX_ATTEMPTS = 6
JOB_RETRY_BASE_SECONDS = 30  # doubles after each attempt: 30 s to 8 min

# LLM calls
LLM_TIMEOUT_SECONDS = 60
LLM_RETRIES = 2
