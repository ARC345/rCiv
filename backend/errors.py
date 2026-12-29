class ResolveInfraError(Exception):
    """Infrastructure (graph / embedder / db) unavailable mid-resolve. The worker marks
    the job failed rather than silently completing. Shared by resolve + scoring to avoid
    a circular import."""
