"""What state a frame is in, for every query that needs to know."""

# The derived status of one frame, as a SQL expression.
#
# DERIVED, NEVER SWEPT -- the rule this schema has now applied four times. A
# frame whose lease has lapsed is claimable again the instant the lease passes,
# with no background task involved, because a background task that dies leaves
# every in-flight frame stuck in `claimed` forever and nothing raises.
#
# The `attempts >= max` arm is what stops that same derivation from stranding a
# poisoned frame in a permanent "about to be retried" state: once it has used
# its attempts it reads as failed, which is both true and terminal, and the job
# containing it can finish.
FRAME_STATUS_SQL = """
    CASE
        WHEN f.status = 'completed' THEN 'completed'
        WHEN f.status = 'failed' THEN 'failed'
        WHEN f.status = 'claimed' AND f.lease_expires_at > %(now)s THEN 'running'
        WHEN f.attempts >= %(max_attempts)s THEN 'failed'
        ELSE 'queued'
    END
"""
