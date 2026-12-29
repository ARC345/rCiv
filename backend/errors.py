class ResolveInfraError(Exception):
    """Infrastructure (graph / embedder / db) unavailable mid-resolve. The worker runs
    the job again later rather than silently completing it. Shared by resolve + scoring to avoid
    a circular import."""
