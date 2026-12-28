from __future__ import annotations

import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")


def test_main_window_constructs_offscreen(qtbot, store, item, tmp_path):
    from minutory_worker.gui.window import MainWindow
    from minutory_worker.presentation import QueueController

    class Api:
        def list_clients(self):
            return [{"id": 52, "name": "Client"}]

        def find_meetings_starting_at(self, start_times):
            return ()

    class Orchestrator:
        def __init__(self):
            self.store = store
            self.api = Api()
            self.work_dir = tmp_path / "work"
            self.calls = []

        def process_stages(self, item_id, stages, *, cancel=None, on_stage=None, on_progress=None):
            return store.get_item(item_id)

        def preflight(self, item_id, *, cancel=None, on_stage, on_progress=None):
            self.calls.append(("preflight", item_id))
            return store.get_item(item_id)

        def retry_artifact(self, item_id, artifact_name, *, on_stage, on_progress=None):
            self.calls.append((artifact_name, item_id))
            return store.get_item(item_id)

    orchestrator = Orchestrator()
    window = MainWindow(
        QueueController(
            store,
            orchestrator.api,
            timezone="Europe/Bucharest",
            api_base_url="https://minutory.test",
        ),
        orchestrator,
    )
    qtbot.addWidget(window)
    assert item.item_id in window.cards
    assert window.isWindow()
    window.coordinator.close()


def test_window_add_edit_clients_and_state_render_offscreen(qtbot, store, tmp_path):
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent
    from PySide6.QtWidgets import QApplication

    from minutory_worker.domain import Stage
    from minutory_worker.gui.window import MainWindow
    from minutory_worker.presentation import QueueController

    class Api:
        def list_clients(self):
            return [{"id": 7, "name": "Acme & Partners"}]

        def find_meetings_starting_at(self, start_times):
            return ()

    class Orchestrator:
        def __init__(self):
            self.store = store
            self.api = Api()
            self.work_dir = tmp_path / "work"
            self.calls = []
            self.pipeline_entered = threading.Event()
            self.pipeline_release = threading.Event()

        def process_stages(self, item_id, stages, *, cancel=None, on_stage=None, on_progress=None):
            self.calls.append(("pipeline", item_id))
            self.pipeline_entered.set()
            self.pipeline_release.wait(2)
            return store.get_item(item_id)

        def preflight(self, item_id, *, cancel=None, on_stage, on_progress=None):
            self.calls.append(("preflight", item_id))
            return store.get_item(item_id)

        def retry_artifact(self, item_id, artifact_name, *, on_stage, on_progress=None):
            self.calls.append((artifact_name, item_id))
            return store.get_item(item_id)

    orchestrator = Orchestrator()
    window = MainWindow(
        QueueController(
            store,
            orchestrator.api,
            timezone="Europe/Bucharest",
            api_base_url="https://minutory.test",
        ),
        orchestrator,
    )
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: bool(window.clients))
    video = tmp_path / "2026-07-12 09-30-00 Review.webm"
    video.write_bytes(b"video")
    rejected = tmp_path / "unsupported.mkv"
    rejected.write_bytes(b"mkv")
    window.add_paths([str(video), str(rejected)])
    qtbot.waitUntil(lambda: len(window.cards) == 2)
    added_id = next(item_id for item_id, card in window.cards.items() if card.name.text() == video.name)
    card = window.cards[added_id]
    assert card.client.itemText(1) == "Acme & Partners"
    assert "unsupported video type" in window.notice.text()
    assert not orchestrator.pipeline_entered.wait(0.1)
    assert card.status.text().strip() == "•  New"
    assert card.title.isEnabled()
    assert card.preset.isEnabled()
    assert card.remove.isEnabled()
    card.client.setCurrentIndex(1)
    card.start.click()
    assert orchestrator.pipeline_entered.wait(1)
    assert not card.title.isEnabled()
    assert not card.preset.isEnabled()
    assert not card.remove.isEnabled()

    dropped = tmp_path / "Dropped meeting.mp4"
    dropped.write_bytes(b"video")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(dropped))])
    event = QDropEvent(
        QPointF(10, 10),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    window.dropEvent(event)
    qtbot.waitUntil(lambda: len(window.cards) == 3)
    dropped_card = next(card for card in window.cards.values() if card.name.text() == dropped.name)
    assert dropped_card.status.text().strip() == "•  New"
    assert dropped_card.title.isEnabled()
    assert dropped_card.preset.isEnabled()
    assert dropped_card.remove.isEnabled()

    orchestrator.pipeline_release.set()
    qtbot.waitUntil(lambda: not window.coordinator.busy)
    window.render_state()
    assert card.title.isEnabled()
    compression_bar = card.progress._segments["compression"][1]
    assert not compression_bar.isHidden()
    card.preset.setCurrentIndex(card.preset.findData("none"))
    assert compression_bar.isHidden()
    card.preset.setCurrentIndex(card.preset.findData("crf22"))
    window.coordinator._progress[added_id] = (Stage.TRANSCRIBE, 50)
    window._pipeline_event("progress", added_id, (Stage.TRANSCRIBE, 50))
    assert card.progress._segments["transcript"][1].value() == 50
    assert window.global_progress.value() > 0
    assert window.global_progress.maximumWidth() > 1000
    assert "color:#4ade80" in window.global_progress_label.text()
    assert window.global_progress_label.objectName() == "overallQueueLabel"
    assert window.scroll_area.verticalScrollBar().objectName() == "queueScrollbar"
    assert window.queue_layout.contentsMargins().right() == 0
    window.scroll_area.verticalScrollBar().setRange(0, 100)
    assert window.queue_layout.contentsMargins().right() == window.scroll_area.verticalScrollBar().width()
    window.scroll_area.verticalScrollBar().setRange(0, 0)
    assert window.queue_layout.contentsMargins().right() == 0
    assert card.progress.objectName() == "pipelineProgress"
    assert card.progress._captions.objectName() == "progressCaptions"
    assert card.progress._segments["audio"][0].__class__.__name__ == "OutlinedLabel"
    assert card.progress._segments["compression"][0].__class__.__name__ == "QLabel"
    assert card.progress._segments["audio"][0].text() == "Audio convert"
    card.progress.resize(1000, card.progress.sizeHint().height())
    card.progress._layout_captions()
    assert all(not separator.isHidden() for separator in card.progress._separators)
    assert all(separator.height() == 20 for separator in card.progress._separators)
    visible_bars = [
        card.progress._segments[key][1]
        for key in ("audio", "compression", "transcript", "speakerid", "upload")
    ]
    for index, separator in enumerate(card.progress._separators):
        left_bar = visible_bars[index]
        right_bar = visible_bars[index + 1]
        assert separator.x() == (left_bar.geometry().right() + right_bar.geometry().left()) // 2
    assert visible_bars[0].width() / sum(bar.width() for bar in visible_bars) == pytest.approx(
        0.05,
        abs=0.01,
    )
    card.title.setText("Manual review")
    card.client.setCurrentIndex(1)
    card.title.editingFinished.emit()
    assert store.get_item(added_id).title == "Manual review"
    assert store.get_item(added_id).client_id == 7
    assert ("pipeline", added_id) in orchestrator.calls

    store.reconcile_success(added_id, Stage.PROBE)
    store.reconcile_success(added_id, Stage.SOURCE)
    meeting_item = store.get_item(added_id)
    meeting_item.server_meeting_id = 99
    store.start_stage(added_id, Stage.MEETING)
    store.persist_stage_output(meeting_item, Stage.MEETING)
    store.finish_stage(added_id, Stage.MEETING)
    store.start_stage(added_id, Stage.VIDEO_UPLOAD)
    store.fail_stage(added_id, Stage.VIDEO_UPLOAD, "Upload failed", "safe diagnostic")
    window.render_state()
    assert card.retry_video.isVisibleTo(window.queue_widget)
    assert "Upload failed" in card.error.text()
    assert "safe diagnostic" in card.details.toPlainText()
    assert card.open_meeting.isVisibleTo(window.queue_widget)
    card.copy_details.click()
    assert QApplication.clipboard().text() == card.details.toPlainText()
    window.retry_artifact(added_id, "video")
    qtbot.waitUntil(lambda: not window.coordinator.busy)
    assert ("video", added_id) in orchestrator.calls
    window.coordinator.close()


@pytest.fixture
def duplicate_window(qtbot, store, tmp_path):
    from minutory_worker.api import ExistingMeeting
    from minutory_worker.gui.window import MainWindow
    from minutory_worker.presentation import QueueController

    class Api:
        """Holds the meetings on the server; clear `gate` to keep a lookup in flight."""

        def __init__(self):
            self.meetings = (
                ExistingMeeting(
                    12, None, "Review <b>Q3</b>", "Acme", "2026-07-12T06:30:00+00:00", "completed"
                ),
            )
            self.error = None
            self.lookups = []
            self.gate = threading.Event()
            self.gate.set()

        def list_clients(self):
            return []

        def find_meetings_starting_at(self, start_times):
            self.lookups.append(start_times)
            found = self.meetings
            assert self.gate.wait(5)
            if self.error:
                raise RuntimeError(self.error)
            return found

    class Orchestrator:
        def __init__(self):
            self.store = store
            self.api = Api()
            self.work_dir = tmp_path / "work"

    orchestrator = Orchestrator()
    window = MainWindow(
        QueueController(
            store, orchestrator.api, timezone="Europe/Bucharest", api_base_url="https://minutory.test"
        ),
        orchestrator,
    )
    window._duplicate_timer.setInterval(0)
    qtbot.addWidget(window)
    wait_for_lookups(qtbot, window, 1)
    yield window
    orchestrator.api.gate.set()
    qtbot.waitUntil(lambda: not window._duplicate_check_running)
    window.coordinator.close()


def wait_for_lookups(qtbot, window, count):
    """Wait until exactly `count` lookups ran and their results were handled."""
    qtbot.waitUntil(
        lambda: (
            len(window.controller.api.lookups) >= count
            and not window._duplicate_check_running
            and not window._duplicate_timer.isActive()
        )
    )
    assert len(window.controller.api.lookups) == count


def add_video(window, tmp_path, name):
    video = tmp_path / name
    video.write_bytes(b"video")
    window.add_paths([str(video)])
    return next(card for card in window.cards.values() if card.name.text() == name)


def edit_time(card, value):
    card.datetime.setText(value)
    card.datetime.editingFinished.emit()


def test_added_duplicate_shows_linked_warning(qtbot, duplicate_window, tmp_path):
    window = duplicate_window
    window.controller.api.gate.clear()
    card = add_video(window, tmp_path, "2026-07-12 09-30-00 Review.mp4")
    unique = add_video(window, tmp_path, "2026-07-13 09-30-00 Review.mp4")
    window.controller.api.gate.set()
    qtbot.waitUntil(lambda: not card.duplicate.isHidden())
    text = card.duplicate.text()
    assert 'href="https://minutory.test/meetings/12"' in text
    assert "Review &lt;b&gt;Q3&lt;/b&gt;" in text
    assert "Acme · 2026-07-12 09:30:00 · completed" in text
    assert card.duplicate.openExternalLinks()
    assert unique.duplicate.isHidden()
    assert "1 video(s) already exist on the server" in window.notice.text()
    assert card.start.isEnabled()


def test_time_edit_rechecks_duplicates(qtbot, duplicate_window, tmp_path):
    window = duplicate_window
    card = add_video(window, tmp_path, "2026-07-12 09-30-00 Review.mp4")
    wait_for_lookups(qtbot, window, 2)
    assert not card.duplicate.isHidden()
    edit_time(card, "2026-07-12T10:00:00")
    assert card.duplicate.isHidden()
    wait_for_lookups(qtbot, window, 3)
    assert card.duplicate.isHidden()
    edit_time(card, "2026-07-12T09:30:00")
    wait_for_lookups(qtbot, window, 4)
    assert not card.duplicate.isHidden()


def test_refresh_updates_queued_and_already_sent_items(qtbot, duplicate_window, tmp_path):
    from minutory_worker.domain import Stage

    window = duplicate_window
    api = window.controller.api
    on_server, api.meetings = api.meetings, ()
    card = add_video(window, tmp_path, "2026-07-12 09-30-00 Review.mp4")
    wait_for_lookups(qtbot, window, 2)
    assert card.duplicate.isHidden()

    api.meetings = on_server
    window.refresh_all()
    wait_for_lookups(qtbot, window, 3)
    assert not card.duplicate.isHidden()

    window.controller.store.reconcile_success(card.item_id, Stage.PROBE)
    window.controller.store.start_stage(card.item_id, Stage.MEETING)
    api.meetings = ()
    window.refresh_all()
    wait_for_lookups(qtbot, window, 4)
    assert card.duplicate.isHidden()


def test_stale_duplicate_results_are_ignored_and_lookups_do_not_overlap(qtbot, duplicate_window, tmp_path):
    window = duplicate_window
    api = window.controller.api
    api.gate.clear()
    edited = add_video(window, tmp_path, "2026-07-12 09-30-00 Edited.mp4")
    removed = add_video(window, tmp_path, "2026-07-12 09-30-00 Removed.mp4")
    qtbot.waitUntil(lambda: len(api.lookups) == 2)
    shown = []
    window._set_duplicates = lambda item_id, meetings: shown.append((item_id, bool(meetings)))

    edit_time(edited, "2026-07-12T10:00:00")
    window.remove_item(removed.item_id)
    qtbot.waitUntil(lambda: window._duplicate_check_pending)
    window.check_duplicates()
    qtbot.wait(20)
    assert len(api.lookups) == 2

    api.gate.set()
    wait_for_lookups(qtbot, window, 3)
    assert (edited.item_id, True) not in shown
    assert removed.item_id not in dict(shown)


def test_failed_duplicate_lookup_is_reported_and_can_run_again(qtbot, duplicate_window, tmp_path):
    window = duplicate_window
    window.controller.api.error = "offline"
    card = add_video(window, tmp_path, "2026-07-12 09-30-00 Review.mp4")
    wait_for_lookups(qtbot, window, 2)
    assert window.notice.text().count("Could not check for existing meetings: offline") == 1
    assert card.duplicate.isHidden()
    window.check_duplicates()
    wait_for_lookups(qtbot, window, 3)
    assert window.notice.text().count("Could not check for existing meetings: offline") == 1
    window.controller.api.error = None
    window.check_duplicates()
    wait_for_lookups(qtbot, window, 4)
    assert not card.duplicate.isHidden()


def test_queued_item_can_be_stopped_edited_and_started_again(qtbot, store, item, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from minutory_worker.domain import WorkerItem
    from minutory_worker.gui.window import MainWindow
    from minutory_worker.presentation import QueueController

    waiting = WorkerItem(source=item.source, title="Waiting", client_id=52)
    store.add_item(waiting)

    class Api:
        def list_clients(self):
            return [{"id": 52, "name": "Client"}]

        def find_meetings_starting_at(self, start_times):
            return ()

    class Orchestrator:
        def __init__(self):
            self.store = store
            self.api = Api()
            self.work_dir = tmp_path / "work"
            self.languages = {}
            self.release = threading.Event()

        def process_stages(self, item_id, stages, *, cancel=None, on_stage=None, on_progress=None):
            self.languages.setdefault(item_id, store.get_item(item_id).language)
            assert self.release.wait(5)
            return store.get_item(item_id)

    orchestrator = Orchestrator()
    window = MainWindow(QueueController(store, orchestrator.api, timezone="Europe/Bucharest"), orchestrator)
    qtbot.addWidget(window)
    window.show()
    window.activateWindow()
    qtbot.waitUntil(lambda: bool(window.clients) and window.isActiveWindow())
    running_card, card = window.cards[item.item_id], window.cards[waiting.item_id]
    assert not card.stop.isEnabled()

    def click_twice(button):
        # Resolve the target again for the second click, as a real double-click would.
        position = button.mapTo(window, button.rect().center())
        for _ in range(2):
            target = window.childAt(position)
            qtbot.mouseClick(target, Qt.MouseButton.LeftButton, pos=target.mapFrom(window, position))
            QApplication.processEvents()

    window.start_pending()
    qtbot.waitUntil(lambda: item.item_id in orchestrator.languages and not running_card.stop.isEnabled())
    assert card.stop.isEnabled()
    assert not card.start.isEnabled()
    assert not card.language.isEnabled()

    window.scroll_area.ensureWidgetVisible(card.stop)
    QApplication.processEvents()
    click_twice(card.stop)
    assert not card.stop.isEnabled()
    assert not window.coordinator.is_scheduled(waiting.item_id)
    assert card.start.isEnabled()
    assert card.language.isEnabled()
    assert "taken out of the queue" in window.notice.text()
    assert window.coordinator.is_scheduled(item.item_id)

    card.language.setCurrentIndex(card.language.findData("en"))
    click_twice(card.start)
    assert window.coordinator.is_queued(waiting.item_id)
    assert card.stop.isEnabled()

    card.stop.setFocus()
    qtbot.keyClick(card.stop, Qt.Key.Key_Space)
    assert not window.coordinator.is_scheduled(waiting.item_id)
    assert window.focusWidget() is card.language
    card.start.setFocus()
    qtbot.keyClick(card.start, Qt.Key.Key_Space)
    assert window.coordinator.is_queued(waiting.item_id)
    assert window.focusWidget() not in (card.stop, card.remove)
    orchestrator.release.set()
    qtbot.waitUntil(lambda: not window.coordinator.busy)
    assert orchestrator.languages == {item.item_id: "ro", waiting.item_id: "en"}
    window.coordinator.close()
