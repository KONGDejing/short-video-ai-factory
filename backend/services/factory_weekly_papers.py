"""Compatibility hook for the retired automatic weekly-paper schedule.

Past paper work, media and submission receipts remain available for auditing.
The three editors now share the daily technology-video production target.
"""


def plan_weekly_papers(db, config, now):
    """Do not enqueue or mutate paper work, even with a copied legacy config."""
    return {
        'status': 'disabled',
        'reason': 'paper_specialist_retired',
        'weekly_paper_target': 0,
    }
