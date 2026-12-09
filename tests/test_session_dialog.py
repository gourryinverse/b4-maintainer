"""Contract: F1 opens a launch dialog rendered from profiles; only confirming launches."""

import json

import pytest
from sessiondata import FakeSessionRunner, FakeWorktrees

from b4_maintainer.adapters.fixture import FixtureSource
from b4_maintainer.app import MaintainerApp, Notice, SeriesList
from b4_maintainer.launchdialog import LaunchDialog
from b4_maintainer.sessions.hub import SessionHub
from b4_maintainer.sessions.store import SessionStore

LISTING = 'provider model thinking\nalpha alpha-large yes\nalpha alpha-small no\n'


def catalog():
    return LISTING


@pytest.fixture
def store(tmp_path):
    return SessionStore(tmp_path / 'var' / 'sessions')


@pytest.fixture
def runner(store):
    return FakeSessionRunner(store)


def make_app(demo_root, store, runner, worktrees=None, **kwargs):
    hub = SessionHub(store, runner, worktrees or FakeWorktrees(), catalog=catalog, **kwargs)
    return MaintainerApp(FixtureSource(demo_root).load, sessions=hub)


async def settle(pilot):
    for _ in range(2):
        await pilot.app.workers.wait_for_complete()
        await pilot.pause()


async def act(pilot, method, *args):
    """Change a dialog widget, then let its messages run."""
    method(*args)
    for _ in range(3):
        await pilot.pause()


async def open_dialog(pilot):
    await settle(pilot)
    await pilot.press('f1')
    await settle(pilot)
    dialog = pilot.app.screen
    assert isinstance(dialog, LaunchDialog)
    return dialog


async def test_f1_opens_a_dialog_for_the_selected_series(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        await settle(pilot)
        item = app.query_one(SeriesList).highlighted_item
        dialog = await open_dialog(pilot)
        assert item.series.subject in dialog.title_text()
        labels = dialog.labels()
        for label in (
            'Goal',
            'Help me review',
            'Artifacts',
            'Inline email draft',
            'Testing apparatus',
        ):
            assert label in labels, label
        assert "pi's default model" in labels and 'dry-run (scripted, no model)' in labels
        assert dialog.selected('model') == 'default'


async def test_moving_through_the_dialog_never_redraws_the_screen_beneath(
    demo_root, store, runner, monkeypatch
):
    """The screen beneath (thousands of rows on a busy list) is not drawn and tinted
    again each time the dialog repaints, as Textual does behind a translucent one:
    moving between its sections stays quick."""
    from textual.renderables.background_screen import BackgroundScreen

    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        drawn = []
        real = BackgroundScreen.__rich_console__
        monkeypatch.setattr(
            BackgroundScreen, '__rich_console__', lambda s, c, o: drawn.append(1) or real(s, c, o)
        )
        for key in ['tab', 'down'] * 6 + ['shift+tab'] * 6:
            await pilot.press(key)
        await pilot.pause()
        assert app.screen is dialog
        assert drawn == []


async def test_escape_cancels_without_launching(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'review')
        await pilot.press('escape')
        await settle(pilot)
        assert not isinstance(app.screen, LaunchDialog)
        assert app.focused is app.query_one(SeriesList)
    assert runner.launches == []


async def test_missing_answers_block_the_launch(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        assert 'Goal is required' in dialog.summary_text()
        await pilot.press('ctrl+s')
        await settle(pilot)
        assert isinstance(app.screen, LaunchDialog)
    assert runner.launches == []


async def test_confirm_launches_once_with_the_composed_request(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        item = app.query_one(SeriesList).highlighted_item
        await act(pilot, dialog.pick, 'goal', 'review')
        await act(pilot, dialog.pick, 'artifacts', 'draft')
        assert 'Help me review this series' in dialog.summary_text()
        await pilot.press('ctrl+s', 'ctrl+s')
        await settle(pilot)
        assert not isinstance(app.screen, LaunchDialog)
        [(sid, request)] = runner.launches
        assert request.prompt.startswith('Help me review this series')
        assert 'inline review reply' in request.prompt
        record = store.record(sid)
        assert (record.series, record.subject) == (item.identity, item.series.subject)
        assert record.choices == {'goal': ['review'], 'artifacts': ['draft']}
        assert (record.harness, record.preset, record.model, record.mode, record.permissions) == (
            'pi',
            'default',
            '',
            'lightweight',
            'read-only',
        )
        assert f'Launched session {store.names()[sid]}' in app.status_text()  # By its name.
        assert item.series.subject in app.drawer_text()


async def test_choices_needing_a_tree_switch_the_mode_until_changed_back(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'reproduce')
        assert dialog.selected('tree:linux') == 'apply'  # A tree: worktree.
        assert 'Worktree suggested' in dialog.summary_text()
        await act(pilot, dialog.pick, 'tree:linux', 'read')
        await act(pilot, dialog.pick, 'artifacts', 'selftest')
        assert dialog.selected('tree:linux') == 'read'


async def test_goals_combine_with_custom_text(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'review')
        await act(pilot, dialog.pick, 'goal', 'bugs')
        await act(pilot, dialog.write, 'goal', 'check the locking in foo_free()')
        assert 'Goal: check the locking in foo_free()' in dialog.summary_text()
        await pilot.press('ctrl+s')
        await settle(pilot)
        [(sid, request)] = runner.launches
        choices = store.record(sid).choices
        assert choices['goal'] == ['review', 'bugs']
        assert choices['goal:text'] == 'check the locking in foo_free()'
        assert request.prompt.index('Help me review') < request.prompt.index('Analyze')
        assert request.prompt.index('Analyze') < request.prompt.index('Goal: check the locking')


async def test_choices_select_default_skills_under_advanced(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        assert not dialog.advanced_open()
        assert dialog.ticked('skills') == ['b4m-artifacts']
        await act(pilot, dialog.pick, 'goal', 'review')
        await act(pilot, dialog.pick, 'apparatus', 'vng')
        # vng needs a tree: worktree mode, which also suggests the branches skill.
        assert dialog.ticked('skills') == ['b4m-artifacts', 'b4m-branches', 'vng']
        assert 'Skills:   b4m-artifacts, b4m-branches, vng' in dialog.summary_text()
        await act(pilot, dialog.pick, 'tree:linux', 'read')  # No sandbox in this test.
        assert dialog.ticked('skills') == ['b4m-artifacts', 'vng']
        await pilot.press('ctrl+s')
        await settle(pilot)
        [(sid, _request)] = runner.launches
        assert store.record(sid).skills == ('b4m-artifacts', 'vng')


async def test_skills_the_maintainer_unticks_stay_off(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'review')
        await act(pilot, dialog.pick, 'apparatus', 'vng')
        await act(pilot, dialog.pick, 'skills', 'vng')  # Untick.
        await act(pilot, dialog.pick, 'artifacts', 'selftest')
        assert dialog.ticked('skills') == ['b4m-artifacts', 'b4m-branches']  # vng stays off.
        await act(pilot, dialog.pick, 'skills', 'vng')  # Tick again: back to the default.
        await act(pilot, dialog.pick, 'apparatus', 'vng')  # Untick the apparatus.
        # A selftest needs a running kernel, so it suggests vng on its own.
        assert dialog.ticked('skills') == ['b4m-artifacts', 'b4m-branches', 'vng']


async def test_worktree_sessions_are_refused_without_a_sandbox(demo_root, store, runner):
    app = make_app(demo_root, store, runner, sandbox=lambda: False)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        assert 'Permissions' not in dialog.labels()  # The mode decides.
        await act(pilot, dialog.pick, 'goal', 'reproduce')
        assert dialog.selected('tree:linux') == 'apply'
        assert 'worktree sessions unavailable' in dialog.summary_text()
        assert 'sandbox' in dialog.summary_text()
        assert not dialog.can_launch()


async def test_worktree_sessions_are_refused_without_a_checkout(demo_root, store, runner):
    trees = FakeWorktrees()
    trees.why = 'project linux has no checkout'
    app = make_app(demo_root, store, runner, trees, sandbox=lambda: True)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'reproduce')
        assert 'has no checkout' in dialog.summary_text() and not dialog.can_launch()


async def test_a_worktree_session_applies_the_series_on_the_chosen_base(demo_root, store, runner):
    trees = FakeWorktrees()
    app = make_app(demo_root, store, runner, trees, sandbox=lambda: True)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        assert not dialog.base_shown()
        await act(pilot, dialog.pick, 'goal', 'reproduce')
        assert dialog.base_shown() and 'the base b4 chooses' in dialog.summary_text()
        await act(pilot, dialog.write, 'base', 'v6.18')
        assert 'applied on v6.18' in dialog.summary_text()
        await pilot.press('ctrl+s')
        await settle(pilot)
        [(sid, _request)] = runner.launches
        assert [(p[0], p[2]) for p in trees.prepared] == [(sid, 'v6.18')]
        record = store.record(sid)
        assert record.mode == 'worktree' and record.permissions == 'execute'
        assert record.worktree is not None


async def test_the_base_field_completes_b4s_suggestions(demo_root, store, runner):
    app = make_app(demo_root, store, runner, sandbox=lambda: True)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'reproduce')
        box = dialog.base_input()
        assert 'mm/mm-unstable' in str(box.placeholder)
        box.focus()
        await pilot.press('m', 'm', '/', 'right')
        assert box.value == 'mm/mm-unstable'


async def test_a_series_that_does_not_apply_shows_b4s_output(demo_root, store, runner):
    trees = FakeWorktrees()
    trees.fail = ('v3 does not apply at HEAD', 'error: patch failed: mm/foo.c:3')
    app = make_app(demo_root, store, runner, trees, sandbox=lambda: True)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'reproduce')
        await pilot.press('ctrl+s')
        await settle(pilot)
        assert runner.launches == []
        assert isinstance(app.screen, Notice)
        text = app.screen.prompt
        assert 'does not apply' in text and 'patch failed: mm/foo.c:3' in text
        assert 'lightweight' in text


async def test_workspace_sessions_cannot_use_a_worktree(demo_root, store, runner):
    app = make_app(demo_root, store, runner, sandbox=lambda: True)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'scope', 'workspace')
        await act(pilot, dialog.pick, 'mode', 'worktree')
        assert 'no series to apply' in dialog.summary_text() and not dialog.can_launch()


async def test_a_workspace_session_uses_the_workspace_profile(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'scope', 'workspace')
        assert 'Question' in dialog.labels() and 'Goal' not in dialog.labels()
        await act(pilot, dialog.write, 'question', 'Which tracked series are waiting on me?')
        await pilot.press('ctrl+s')
        await settle(pilot)
        [(sid, request)] = runner.launches
        record = store.record(sid)
        assert (record.scope, record.series, record.profile_id) == ('workspace', '', 'workspace')
        assert 'waiting on me' in request.prompt


async def test_f1_in_the_reader_targets_the_open_series(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        await settle(pilot)
        await pilot.press('down', 'enter')
        await settle(pilot)
        reading = app.reading
        dialog = await open_dialog(pilot)
        assert reading.series.subject in dialog.title_text()
        await pilot.press('escape')
        await settle(pilot)
        assert app.reading is reading


async def test_without_a_runner_f1_explains_instead(demo_root, store, runner):
    runner.blocker_reason = 'phase 1 sessions need tmux'
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        await settle(pilot)
        await pilot.press('f1')
        await settle(pilot)
        assert isinstance(app.screen, Notice)
        assert 'need tmux' in app.screen.prompt
    assert runner.launches == []


async def test_maintainer_profiles_replace_built_ins(demo_root, store, runner, tmp_path):
    mine = tmp_path / 'profiles'
    mine.mkdir()
    (mine / 'series.toml').write_text(
        'id = "series"\nversion = 2\nlabel = "Mine"\n'
        '[[fields]]\nid = "ask"\nlabel = "My question"\nkind = "text"\n'
    )
    app = make_app(demo_root, store, runner, profiles_dir=mine)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        assert 'My question' in dialog.labels() and 'Goal' not in dialog.labels()


async def test_tab_moves_between_sections_and_shift_tab_back(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'review')  # Launch is skipped while disabled.
        sections = [
            'goal',
            'goal:text',
            'artifacts',
            'artifacts:text',
            'apparatus',
            'command',
            'package',
            'tree:linux',
            'tree:qemu',
            'model',
            'unconfined',  # The sandbox opt-out, a Tab stop of its own.
            'advanced',
            'launch',
            'cancel',
            'scope',
        ]
        seen = []
        for _ in sections:
            seen.append(dialog.focused_section())
            await pilot.press('tab')
        assert seen == sections
        assert dialog.focused_section() == 'goal'
        await pilot.press('shift+tab', 'shift+tab')
        assert dialog.focused_section() == 'cancel'


async def test_keys_pick_choices_within_a_section(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        assert dialog.focused_section() == 'goal'
        await pilot.press('enter')  # The highlighted first goal.
        await pilot.press('tab', 'tab', 'space')  # Artifacts: the first one.
        await pilot.press('tab', 'tab', 'space')  # Apparatus: vng.
        await pilot.pause()
        assert dialog.ticked('goal') == ['review']
        assert dialog.ticked('artifacts') == ['quality']
        assert dialog.ticked('apparatus') == ['vng']
        assert dialog.ticked('skills') == ['b4m-artifacts', 'b4m-branches', 'vng']


def add_presets(demo_root, presets):
    path = demo_root / 'workspace.json'
    config = json.loads(path.read_text())
    config['models'] = presets
    path.write_text(json.dumps(config))


async def test_presets_are_listed_and_unknown_models_disabled(demo_root, store, runner):
    add_presets(
        demo_root,
        [
            {'id': 'deep', 'model': 'alpha/alpha-large', 'thinking': 'high'},
            {'id': 'gone', 'model': 'gamma/old'},
        ],
    )
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        assert 'deep (alpha/alpha-large)' in dialog.labels()
        assert dialog.option_disabled('model', 'gone')
        assert not dialog.option_disabled('model', 'deep')
        await act(pilot, dialog.pick, 'goal', 'review')
        await act(pilot, dialog.pick, 'model', 'deep')
        assert 'alpha/alpha-large' in dialog.summary_text()
        await pilot.press('ctrl+s')
        await settle(pilot)
        [(sid, _request)] = runner.launches
        record = store.record(sid)
        assert (record.preset, record.model, record.thinking) == (
            'deep',
            'alpha/alpha-large',
            'high',
        )


async def test_advanced_picks_any_catalog_model_and_thinking(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'review')
        await act(pilot, dialog.pick, 'other-model', 'alpha/alpha-small')
        await act(pilot, dialog.pick, 'thinking', 'low')
        assert 'alpha/alpha-small' in dialog.summary_text()
        await pilot.press('ctrl+s')
        await settle(pilot)
        [(sid, _request)] = runner.launches
        record = store.record(sid)
        assert (record.preset, record.model, record.thinking) == (
            'alpha/alpha-small',
            'alpha/alpha-small',
            'low',
        )


async def test_dry_run_is_always_offered(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'review')
        await act(pilot, dialog.pick, 'model', 'dry-run')
        await pilot.press('ctrl+s')
        await settle(pilot)
        [(sid, _request)] = runner.launches
        assert store.record(sid).model == 'b4m/dry-run'


async def test_the_prompt_package_lists_sources_and_launches_the_ticked_ones(
    demo_root, store, runner
):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        assert 'Prompt package' in dialog.labels()
        assert dialog.ticked('package') == ['mbox']  # Available sources start ticked.
        assert dialog.option_disabled('package', 'sashiko')  # The demo has no review.
        await act(pilot, dialog.pick, 'goal', 'review')
        assert 'Series mbox and thread' in dialog.summary_text()
        await act(pilot, dialog.pick, 'package', 'mbox')
        assert 'the task prompt only' in dialog.summary_text()
        await pilot.press('ctrl+s')
        await settle(pilot)
        [(sid, _request)] = runner.launches
        assert store.record(sid).context == ()
        assert not (store.directory(sid) / 'work' / 'context' / 'thread.mbx').exists()


async def test_pis_model_list_is_read_in_the_background_at_startup(demo_root, store, runner):
    import threading

    calls = []

    def slow_catalog():
        calls.append(threading.current_thread() is threading.main_thread())
        return LISTING

    hub = SessionHub(store, runner, FakeWorktrees(), catalog=slow_catalog)
    app = MaintainerApp(FixtureSource(demo_root).load, sessions=hub)
    async with app.run_test(size=(180, 50)) as pilot:
        await settle(pilot)
        assert calls == [False]  # Read once, off the UI thread, before any F1.
        await open_dialog(pilot)
        assert calls == [False]  # F1 used it.
    assert runner.launches == []


async def test_the_summary_names_the_guidance_and_its_commit(demo_root, store, runner, tmp_path):
    from b4_maintainer.sessions.skills import Skill

    kernel = Skill(
        'kernel',
        'Kernel review.',
        tmp_path / 'k',
        tmp_path / 'rp',
        'review-prompts',
        'd048f8742f67',
    )
    app = make_app(demo_root, store, runner, guidance=lambda: ([kernel], []))
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'review')
        assert 'Guidance: review-prompts d048f8742f67' in dialog.summary_text()
        assert 'Skills:   b4m-artifacts, kernel' in dialog.summary_text()


async def test_a_command_goes_first_in_the_prompt(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        assert 'Command, put before the task (e.g. /goal)' in dialog.labels()
        await act(pilot, dialog.pick, 'goal', 'review')
        await act(pilot, dialog.write, 'command', '/goal')
        assert 'Prompt:\n  /goal Help me review this series' in dialog.summary_text()
        await pilot.press('ctrl+s')
        await settle(pilot)
        [(_sid, request)] = runner.launches
        assert request.prompt.startswith('/goal Help me review this series')


async def test_a_limit_that_blocks_the_launch_is_said_first(demo_root, store, runner):
    import dataclasses

    from textual.widgets import Button

    app = make_app(demo_root, store, runner, sandbox=lambda: True)
    hub = app._sessions
    situation = hub.situation
    hub.situation = lambda *a, **k: dataclasses.replace(situation(*a, **k), live_builds=2)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'review')
        assert dialog.can_launch()  # A read-only session builds nothing.
        await act(pilot, dialog.pick, 'apparatus', 'vng')  # Needs a worktree.
        assert not dialog.can_launch()
        first = dialog.summary_text().splitlines()[0]
        assert first.startswith('Cannot launch: 2 worktree sessions are live (max_builds = 2)')
        assert '[sessions] max_builds' in first  # Where to raise it.
        button = dialog.query_one('#launch-go', Button)
        assert button.disabled and 'Cannot launch' in str(button.label)
        await act(pilot, dialog.pick, 'apparatus', 'vng')
        await act(pilot, dialog.pick, 'tree:linux', 'read')
        assert dialog.can_launch() and str(button.label) == 'Launch (ctrl+s)'


async def test_a_series_that_conflicts_offers_to_hand_it_to_the_agent(demo_root, store, runner):
    from b4_maintainer.branchscreen import Pick

    trees = FakeWorktrees()
    trees.fail = ('v3 does not apply at HEAD', 'error: patch failed: mm/foo.c:3', 'b' * 40)
    app = make_app(demo_root, store, runner, trees, sandbox=lambda: True)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'reproduce')
        await pilot.press('ctrl+s')
        await settle(pilot)
        assert runner.launches == []
        offer = app.screen
        assert isinstance(offer, Pick)
        assert 'does not apply' in offer.title_text and 'patch failed' in offer.title_text
        assert [key for key, _label in offer.choices] == ['agent', 'none']
        await pilot.press('down', 'enter')  # Don't apply.
        await settle(pilot)
        assert runner.launches == [] and trees.unapplied == []
        assert 'Not launched' in app.status_text()
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'reproduce')
        await pilot.press('ctrl+s')
        await settle(pilot)
        await pilot.press('enter')  # Hand it to the agent.
        await settle(pilot)
        [(sid, _request)] = runner.launches
        assert trees.unapplied == [(sid, trees.unapplied[0][1], 'b' * 40)]
        assert store.record(sid).worktree.agent_applies


async def test_the_default_model_setting_is_preselected_and_launched(demo_root, store, runner):
    path = demo_root / 'workspace.json'
    config = json.loads(path.read_text())
    config.setdefault('sessions', {})['default_model'] = 'alpha/alpha-small'
    config['sessions']['default_thinking'] = 'low'
    path.write_text(json.dumps(config))
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        assert dialog.selected('model') == 'default'
        assert 'default: alpha/alpha-small, thinking low' in dialog.labels()
        assert "pi's default model" in dialog.labels()  # Still offered.
        await act(pilot, dialog.pick, 'goal', 'review')
        assert 'alpha/alpha-small' in dialog.summary_text()
        await pilot.press('ctrl+s')
        await settle(pilot)
        [(sid, _request)] = runner.launches
        assert (store.record(sid).model, store.record(sid).thinking) == ('alpha/alpha-small', 'low')


async def test_the_sandbox_stays_on_unless_ticked_off_with_a_red_warning(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        warning = dialog.query_one('#launch-unconfined')
        assert dialog.ticked('unconfined') == [] and not warning.display  # Off by default.
        assert 'Sandbox:' not in dialog.summary_text()
        await act(pilot, dialog.pick, 'goal', 'review')
        await act(pilot, dialog._lists['unconfined'].select, 'off')
        assert warning.display and 'NO SANDBOX' in str(warning.render())
        assert warning.styles.background.hex.upper() == '#E01B24'  # Bright red.
        assert 'Sandbox:  NONE' in dialog.summary_text()
        assert 'writes only' not in dialog.summary_text()  # No limits claimed.
        await pilot.press('ctrl+s')
        await settle(pilot)
        [(sid, _request)] = runner.launches
        assert store.record(sid).unconfined


async def test_a_launch_left_as_it_is_is_confined(demo_root, store, runner):
    app = make_app(demo_root, store, runner)
    async with app.run_test(size=(180, 50)) as pilot:
        dialog = await open_dialog(pilot)
        await act(pilot, dialog.pick, 'goal', 'review')
        await pilot.press('ctrl+s')
        await settle(pilot)
        [(sid, _request)] = runner.launches
        assert not store.record(sid).unconfined
