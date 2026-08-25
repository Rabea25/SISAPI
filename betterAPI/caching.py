"""
Cache keys and their invalidation.

The rule this module exists to enforce: **cache what is stable, never cache
what is live.** The expensive part of the availability endpoint is assembling
the term's course catalogue -- offerings, sections, meeting times, prerequisite
chains -- and that is identical for every student in a cohort and changes only
when an administrator edits it. Free seats are the opposite: they change
several times a second during registration week, and a stale one is a student
told to take a section that filled up thirty seconds ago.

So the catalogue is cached and the seat counts are read live on every request,
then merged. Caching the whole response would be faster and wrong.

Invalidation is by version counter rather than key deletion. A catalogue key
depends on the term and the student's departments, so there is no small set of
keys to delete when an offering changes -- and Redis `KEYS`/`SCAN` sweeps are
exactly the thing you regret at scale. Bumping an integer that is part of every
key retires the whole generation at once, and the orphans expire on their own.
"""

import logging

from django.core.cache import cache
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

logger = logging.getLogger(__name__)

# The current term is read on nearly every request and changes a few times a
# year.
CURRENT_TERM_KEY = "sis:term:current"
CURRENT_TERM_TTL = 60 * 60  # an hour; the signal below is what really keeps it fresh

# Cached separately from any student, so one build serves a whole cohort.
CATALOGUE_TTL = 60 * 15
CATALOGUE_VERSION_KEY = "sis:catalogue:version"

# `None` is a legitimate cached value -- "there is genuinely no current term" is
# a fact worth remembering, and re-querying for it on every request would make
# the miss path the common one during setup.
NO_TERM = "__no_current_term__"


def catalogue_key(term_id, departments):
    return (
        f"sis:catalogue:{catalogue_version()}:{term_id}:"
        f"{','.join(sorted(departments))}"
    )


def catalogue_version():
    version = cache.get(CATALOGUE_VERSION_KEY)
    if version is None:
        version = 1
        # No expiry: the version outlives the entries it stamps.
        cache.set(CATALOGUE_VERSION_KEY, version, None)
    return version


def invalidate_catalogue():
    """Retire every cached catalogue by moving the generation on."""
    try:
        cache.incr(CATALOGUE_VERSION_KEY)
    except ValueError:
        # Nothing to increment -- the counter expired or was never set. Setting
        # it establishes a generation nobody is holding entries under.
        cache.set(CATALOGUE_VERSION_KEY, 1, None)


def invalidate_current_term():
    cache.delete(CURRENT_TERM_KEY)


def _on_term_change(sender, **kwargs):
    invalidate_current_term()
    # A term's registration window and credit ceiling are part of what the
    # catalogue feeds.
    invalidate_catalogue()


def _on_catalogue_change(sender, **kwargs):
    invalidate_catalogue()


def _on_course_membership_change(sender, action, **kwargs):
    # m2m_changed fires several times per operation; only the completed ones
    # are worth acting on.
    if action in ("post_add", "post_remove", "post_clear"):
        invalidate_catalogue()


def register_invalidation():
    """
    Wired up from apps.ready() so the signals connect exactly once.

    `weak=False` is load-bearing. Django holds signal receivers weakly by
    default, and these handlers are module-level functions referenced only by
    the connection itself -- with the default they are garbage collected as
    soon as this function returns, and every invalidation silently stops
    happening. Nothing errors; the cache simply never expires. The tests in
    test_caching.py caught it because they assert on the *outcome* of an edit
    rather than on the signal being connected.
    """
    from django.db.models.signals import m2m_changed

    from .models import Course, Registration, SchedulePattern, Term, TimeSlot

    for signal in (post_save, post_delete):
        signal.connect(
            _on_term_change, sender=Term, weak=False,
            dispatch_uid=f"sis_term_{signal}",
        )
        for model in (Registration, SchedulePattern, TimeSlot, Course):
            signal.connect(
                _on_catalogue_change, sender=model, weak=False,
                dispatch_uid=f"sis_catalogue_{model.__name__}_{signal}",
            )

    # Course.departments and Course.prerequisites are many-to-many: editing
    # them fires m2m_changed, not post_save, so a cache listening only for
    # post_save keeps serving the old membership.
    for through in (Course.departments.through, Course.prerequisites.through):
        m2m_changed.connect(
            _on_course_membership_change, sender=through, weak=False,
            dispatch_uid=f"sis_m2m_{through.__name__}",
        )
