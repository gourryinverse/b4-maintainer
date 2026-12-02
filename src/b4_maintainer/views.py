# SPDX-License-Identifier: GPL-2.0-or-later
"""Sidebar views: membership is precomputed so switching never rescans items."""

from dataclasses import dataclass
from typing import Callable, Iterable

from .model import WorkItem
from .workspace import Workspace


@dataclass(frozen=True)
class View:
    id: str
    label: str
    kind: str


class ViewIndex:
    def __init__(self, ws: Workspace, items: Iterable[WorkItem]) -> None:
        self.workspace = ws
        self.needs_setup = not ws.profiles
        everything = tuple(items)
        items = tuple(i for i in everything if not i.hidden)
        hidden = tuple(i for i in everything if i.hidden)
        # Review queues drop series whose review is over (merged or otherwise landed)
        # and discussions, which are conversations rather than review work.
        talk = tuple(i for i in items if i.series.discussion and not _robot(i))
        reports = tuple(i for i in items if i.series.discussion and _robot(i))
        unmerged = tuple(
            i for i in items if not (i.state.mainline_complete or i.landed or i.series.discussion)
        )
        # The maintainer's own quiet series (history) stay out of the queues; My Unmerged
        # Submissions and the branch views keep them.
        active = tuple(i for i in unmerged if not i.history)
        # A branch view lists what its branch holds: linux-next carries the staging
        # branches, so a series fully there has ended review but stays staged until
        # mainline has it.
        staged = tuple(i for i in items if not (i.state.mainline_complete or i.series.discussion))
        me = set(ws.me)

        specs: list[tuple[View, Callable[[WorkItem], bool], tuple[WorkItem, ...]]] = []
        multi = len(ws.projects) > 1
        specs.append((View('all', 'All projects' if multi else 'All', 'all'), _always, active))
        if talk:  # Right under All, so conversations stand out.
            specs.append((View('discussions', 'Discussions', 'builtin'), _always, talk))
        if reports:
            specs.append((View('robots', 'Robots', 'builtin'), _always, reports))
        # A profile carrying its project's label stands in for that project's view.
        named = {(prof.project, prof.label) for prof in ws.profiles if prof.enabled}
        for p in ws.projects:
            if (p.id, p.label) in named:
                continue
            specs.append(
                (
                    View(f'project:{p.id}', p.label, 'project'),
                    lambda i, pid=p.id: i.project == pid or pid in i.candidates,
                    active,
                )
            )
        for prof in ws.profiles:
            if prof.enabled:
                specs.append(
                    (
                        View(f'profile:{prof.id}', prof.label, 'profile'),
                        # Series staged in a viewed ref move to that ref's view.
                        lambda i, pid=prof.id: pid in i.profiles and not i.stage,
                        active,
                    )
                )
                if prof.fixes_view:  # Staged ones too: a browse of the profile's fixes.
                    specs.append(
                        (
                            View(f'fixes:{prof.id}', prof.fixes_view, 'fixes'),
                            lambda i, pid=prof.id: pid in i.profiles and i.series.has_fixes,
                            active,
                        )
                    )
        specs += [
            (View('responses', 'Responses', 'builtin'), lambda i: bool(i.unread_msgids), items),
            (
                View('responsibilities', 'My Responsibilities', 'builtin'),
                lambda i: i.responsible,
                active,
            ),
            (
                View('unmerged', 'My Unmerged Submissions', 'builtin'),
                lambda i: i.series.author_email.lower() in me,
                unmerged,
            ),
            (View('review', 'To Review', 'builtin'), lambda i: i.state.to_review, active),
            (View('cached', 'Cached', 'builtin'), _always, items),
        ]
        if any(i.watched for i in talk + reports):
            specs.append(
                (View('watching', 'Watching', 'builtin'), lambda i: i.watched, talk + reports)
            )
        if any(i.state.draft for i in items):
            specs.append((View('drafts', 'Drafts', 'builtin'), lambda i: i.state.draft, items))
        if hidden:
            specs.append((View('hidden', 'Hidden', 'builtin'), _always, hidden))
        # Upstream branches last: the sidebar heads them apart from the list views.
        for p in ws.projects:
            for ref in p.refs:
                if ref.view:
                    specs.append(
                        (
                            View(f'ref:{p.id}:{ref.name}', ref.view, 'ref'),
                            lambda i, pid=p.id, name=ref.name: i.project == pid and i.stage == name,
                            staged,
                        )
                    )

        self.views: tuple[View, ...] = tuple(v for v, _, _ in specs)
        self._members: dict[str, tuple[WorkItem, ...]] = {
            v.id: tuple(i for i in pool if pred(i)) for v, pred, pool in specs
        }

    def items(self, view_id: str) -> tuple[WorkItem, ...]:
        return self._members[view_id]

    def count(self, view_id: str) -> int:
        return len(self._members[view_id])


def _always(item: WorkItem) -> bool:
    return True


SYZBOT_DOMAIN = '@syzkaller.appspotmail.com'  # syzbot+<hash>@…: one sender per bug.
ROBOT_SENDERS = frozenset({'lkp@intel.com'})  # The kernel test robot's build reports.
ROBOT_NAMES = frozenset({'kernel test robot'})  # Its performance reports: testers' own.


def _robot(item: WorkItem) -> bool:
    """A robot's report: syzbot's ([syzbot] tag, or its sender) or the kernel test robot's."""
    s = item.series
    return (
        'syzbot' in s.prefixes
        or s.author_email.endswith(SYZBOT_DOMAIN)
        or s.author_email in ROBOT_SENDERS
        or s.author_name.lower() in ROBOT_NAMES
    )
