# SPDX-License-Identifier: GPL-2.0-or-later
"""Immutable work-item records shared by adapters, views, and the UI."""

import collections
import datetime
import enum
from dataclasses import dataclass, field, replace
from typing import Optional


class Authority(enum.IntEnum):
    """Ref authority; lower values outrank higher ones."""

    MAINLINE = 0
    ACCEPTANCE = 1
    PRELIMINARY = 2


class Coverage(enum.Enum):
    FULL = 'full'
    PARTIAL = 'partial'
    NONE = 'none'
    UNCHECKED = 'unchecked'
    STALE = 'stale'


class Progress(enum.Enum):
    NONE = 'none'
    PARTIAL = 'partial'
    DONE = 'done'


# (ref label, ref authority, coverage)
RefEvidence = tuple[str, Authority, Coverage]
# (trailer kind: acked/reviewed/tested, reviewer identity)
Tag = tuple[str, str]


@dataclass(frozen=True)
class Trailers:
    acked: int = 0
    reviewed: int = 0
    tested: int = 0

    @classmethod
    def of(cls, tags: frozenset[Tag]) -> 'Trailers':
        counts = collections.Counter(kind for kind, _ in tags)
        return cls(counts['acked'], counts['reviewed'], counts['tested'])

    def __add__(self, other: 'Trailers') -> 'Trailers':
        return Trailers(
            self.acked + other.acked, self.reviewed + other.reviewed, self.tested + other.tested
        )


@dataclass(frozen=True)
class Patch:
    """A posted patch; tags carried in its commit message are kept apart from replies."""

    counter: int
    msgid: str
    subject: str
    replied: frozenset[Tag] = frozenset()
    carried: frozenset[Tag] = frozenset()
    # Fixes: trailer values (commit and subject), and whether it Cc's stable.
    fixes: tuple[str, ...] = ()
    stable: bool = False

    @property
    def trailers(self) -> Trailers:
        """All evidence, deduplicated by reviewer across commit and replies."""
        return Trailers.of(self.replied | self.carried)

    @property
    def reply_trailers(self) -> Trailers:
        return Trailers.of(self.replied)

    @property
    def carried_trailers(self) -> Trailers:
        return Trailers.of(self.carried)


@dataclass(frozen=True)
class Series:
    """One posting of a series, as parsed from mail."""

    identity: str
    subject: str
    revision: int
    expected: int
    complete: bool
    has_cover: bool
    author_name: str
    author_email: str
    sent: Optional[datetime.datetime]
    patches: tuple[Patch, ...]
    cover_trailers: Trailers = Trailers()
    change_id: Optional[str] = None
    lists: tuple[str, ...] = ()
    recipients: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()
    msgids: tuple[str, ...] = ()
    preview_label: str = ''
    preview: str = ''
    source: str = ''
    # A conversation without patches: the first message stands in for a cover letter.
    discussion: bool = False
    # Subject prefix words, lower case ("ndctl", "patch", "v2", "rfc"): a project tag
    # here routes a series on a shared list (see Project.subject_tags).
    prefixes: tuple[str, ...] = ()

    def list_candidates(self) -> tuple[str, ...]:
        """List IDs plus recipients in lore's name.domain list-ID form.

        Archives keep one copy of a cross-posted message, so List-Id alone
        under-reports membership; routing matches these against configured lists.
        """
        converted = tuple(addr.replace('@', '.', 1) for addr in self.recipients)
        return tuple(dict.fromkeys(self.lists + converted))

    @property
    def message_id(self) -> str:
        """The series' own Message-ID: its cover letter's (a discussion's first
        message's), else patch 1's."""
        if self.identity.startswith('thread:'):
            return self.identity.removeprefix('thread:')
        patches = {p.msgid for p in self.patches}
        cover = next((m for m in self.msgids if m not in patches), '') if self.has_cover else ''
        if cover:
            return cover
        if self.patches:
            return self.patches[0].msgid
        return self.msgids[0] if self.msgids else ''

    @property
    def has_fixes(self) -> bool:
        """Any patch carries a Fixes: tag (Cc'd to stable or not)."""
        return any(p.fixes for p in self.patches)

    @property
    def cc_stable(self) -> bool:
        """Any patch Cc's stable: a fix meant for stable kernels."""
        return any(p.stable for p in self.patches)

    def trailer_totals(self) -> tuple[int, int, int]:
        total = self.cover_trailers
        for patch in self.patches:
            total = total + patch.trailers
        return total.acked, total.reviewed, total.tested


@dataclass(frozen=True)
class Message:
    msgid: str
    author_name: str
    author_email: str
    date: Optional[datetime.datetime]
    subject: str
    body: str
    tags: frozenset[Tag] = frozenset()


@dataclass(frozen=True)
class Reply:
    message: Message
    depth: int


@dataclass(frozen=True)
class Post:
    """A cover letter (counter 0) or patch with its own discussion."""

    counter: int
    message: Message
    description: str
    diff: str
    replies: tuple[Reply, ...] = ()


@dataclass(frozen=True)
class SeriesThread:
    """One revision's postings and discussion, loaded on demand for reading."""

    identity: str
    revision: int
    cover: Optional[Post]
    patches: tuple[Post, ...]
    unattached: tuple[Reply, ...] = ()
    # A conversation: the cover is its first message.
    discussion: bool = False


SEVERITIES = ('critical', 'high', 'medium', 'low')


@dataclass(frozen=True)
class Finding:
    """One Sashiko finding; severity is lower-case, one of SEVERITIES."""

    severity: str
    problem: str
    explanation: str = ''
    preexisting: bool = False
    # (file, line) pairs the finding points at.
    locations: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class SashikoPatch:
    msgid: str
    part: int
    status: str
    findings: tuple[Finding, ...] = ()
    inline_review: str = ''


@dataclass(frozen=True)
class SashikoReview:
    """Sashiko's review of one posting: list status, plus details when fetched."""

    status: str
    critical: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0
    url: str = ''
    baseline: str = ''
    model: str = ''
    patches: tuple[SashikoPatch, ...] = ()

    @property
    def findings(self) -> int:
        """New findings; Sashiko's counts exclude pre-existing ones."""
        return self.critical + self.high + self.medium + self.low

    @property
    def worst(self) -> str:
        return next((s for s in SEVERITIES if getattr(self, s)), '')


@dataclass(frozen=True)
class SeriesState:
    """Per-series state owned by native stores or client state, read via adapters."""

    unread: int = 0
    # A patch Cc's stable and the series has not landed in a review-ending ref.
    stable_pending: bool = False
    progress: Progress = Progress.NONE
    draft: bool = False
    to_review: bool = False
    tree: tuple[RefEvidence, ...] = ()
    # Patches (by number) a tracked upstream branch holds; the maintainer's own are not.
    upstream_patches: frozenset[int] = frozenset()

    @property
    def mainline_complete(self) -> bool:
        return any(a == Authority.MAINLINE and c == Coverage.FULL for _, a, c in self.tree)


@dataclass(frozen=True)
class WorkItem:
    """A series identity routed into the workspace, with its current state."""

    series: Series
    state: SeriesState
    project: Optional[str] = None
    project_short: str = ''
    candidates: tuple[str, ...] = ()
    profiles: frozenset[str] = field(default_factory=frozenset)
    versions: tuple[int, ...] = ()
    # Touches files the maintainer maintains (e.g. MAINTAINERS M: entries).
    responsible: bool = False
    # The author's role in the project's MAINTAINERS: 'maintainer', 'reviewer', or ''.
    author_role: str = ''
    # Dismissed by the maintainer; shown only in the Hidden view.
    hidden: bool = False
    # Unread direct replies to mail the maintainer sent, by message ID.
    unread_msgids: frozenset[str] = frozenset()
    # Mail sources of every posting merged into this item (all revisions).
    sources: tuple[str, ...] = ()
    # Most advanced ref with a sidebar view that holds this series, by config order.
    stage: str = ''
    # Fully in a ref that ends review (mainline, linux-next): out of every queue.
    landed: bool = False
    # Sashiko's review of this posting, from the last refresh; None if unknown.
    sashiko: Optional[SashikoReview] = None
    # A discussion the maintainer follows ($); b4 tracks series only.
    watched: bool = False
    # Its newest message (a posting or a reply), from the mail cache; None if unknown.
    last_activity: Optional[datetime.datetime] = None
    # The maintainer's own series, quiet since before the browse window: kept for My
    # Unmerged Submissions (and the ref views), out of the review queues.
    history: bool = False
    # Each other revision's posting (oldest first), to read or compare; .series is the
    # latest.
    older: tuple[Series, ...] = ()

    @property
    def identity(self) -> str:
        return self.series.identity

    def at_revision(self, revision: int) -> Optional['WorkItem']:
        """This series as posted at *revision* (itself at the latest; None if unknown).
        Sashiko's review is of the latest posting, so an older one has none."""
        if revision == self.series.revision:
            return self
        posting = next((s for s in self.older if s.revision == revision), None)
        if posting is None:
            return None
        return replace(self, series=posting, sashiko=None)
