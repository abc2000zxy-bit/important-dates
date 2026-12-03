"""Important Dates: reminders for birthdays and anniversaries (Kivy + Android)."""
import calendar
import hashlib
import json
import os
import uuid
from datetime import date, datetime, time, timedelta

from kivy.app import App
from kivy.core.window import Window
from kivy.factory import Factory
from kivy.graphics.texture import Texture
from kivy.lang import Builder
from kivy.metrics import dp
from kivy.utils import platform

ANDROID = platform == "android"
PACKAGE = "org.importantdates"
ACTION_REMINDER = "org.importantdates.REMINDER"
DATA_FILE = "dates_reminders.json"
REMIND_HOUR = 9  # reminders fire at 09:00
REMIND_OPTIONS = {
    "On the day": 0,
    "1 day before": 1,
    "1 week before": 7,
    "1 month before": 30,
}

# Matches the Java side: PendingIntent.FLAG_*
FLAG_UPDATE_CURRENT = 134217728
FLAG_NO_CREATE = 536870912
FLAG_IMMUTABLE = 67108864

# Badge colours
RED = (0.98, 0.45, 0.40, 1)
AMBER = (0.99, 0.76, 0.30, 1)
TEAL = (0.32, 0.86, 0.72, 1)
GREY = (0.60, 0.64, 0.75, 1)

if ANDROID:
    from jnius import PythonJavaClass, autoclass, java_method
    from android.permissions import request_permissions

    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    Intent = autoclass("android.content.Intent")
    PendingIntent = autoclass("android.app.PendingIntent")
    Context = autoclass("android.content.Context")
    Settings = autoclass("android.provider.Settings")
    Uri = autoclass("android.net.Uri")
    TextToSpeech = autoclass("android.speech.tts.TextToSpeech")
    JLocale = autoclass("java.util.Locale")
    SDK_INT = autoclass("android.os.Build$VERSION").SDK_INT
else:
    SDK_INT = 0


# ---------- date helpers ----------

def safe_date(year, month, day):
    """Clamp the day to the month's length (29 Feb -> 28 Feb in non-leap years)."""
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day, last))


def request_code(reminder_id):
    """Same as Java: first 4 bytes of SHA-256(id), masked positive."""
    digest = hashlib.sha256(reminder_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


def next_occurrence(item, today):
    """Next date the item falls on (on or after today)."""
    d = date.fromisoformat(item["date"])
    if not item.get("yearly"):
        return d
    occ = safe_date(today.year, d.month, d.day)
    if occ < today:
        occ = safe_date(today.year + 1, d.month, d.day)
    return occ


def upcoming_alarm(item, now):
    """(occurrence date, trigger datetime) for the next alarm still in the future, or None."""
    d = date.fromisoformat(item["date"])
    remind = max(0, int(item.get("remind", 7)))
    yearly = bool(item.get("yearly"))
    years = (now.year, now.year + 1) if yearly else (d.year,)
    for year in years:
        occ = safe_date(year, d.month, d.day) if yearly else d
        trig = datetime.combine(occ - timedelta(days=remind), time(REMIND_HOUR, 0))
        if trig > now:
            return occ, trig
    return None


def when_text(occ, today):
    days = (occ - today).days
    if days < 0:
        return "Passed"
    if days == 0:
        return "Today"
    if days == 1:
        return "Tomorrow"
    if days < 7:
        return f"In {days} days"
    weeks = days // 7
    return f"In {weeks} week" + ("s" if weeks != 1 else "")


def badge_color(occ, today):
    days = (occ - today).days
    if days < 0:
        return GREY
    if days <= 1:
        return RED
    if days <= 7:
        return AMBER
    return TEAL


def reminder_sentence(title, occ, today):
    days = (occ - today).days
    if days <= 0:
        when = "is today"
    elif days == 1:
        when = "is tomorrow"
    else:
        when = f"is in {days} days"
    return f"{title} {when} ({occ:%a} {occ.day} {occ:%b %Y})"


# ---------- storage ----------

class Store:
    def __init__(self, path):
        self.path = path

    def load(self):
        if not os.path.exists(self.path):
            return []
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f).get("items", [])
        except (OSError, ValueError):
            return []

    def save(self, items):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"items": items}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)


# ---------- Android alarms ----------
# ReminderScheduler.java is package-private, so Python cannot call it.
# These functions schedule the same PendingIntents with the same request
# codes and extras, so AlarmReceiver handles them exactly as before.

def pending_intent(ctx, item, occ, create):
    intent = Intent()
    intent.setClassName(ctx.getPackageName(), PACKAGE + ".AlarmReceiver")
    intent.setAction(ACTION_REMINDER)
    intent.putExtra("reminder_id", item["id"])
    intent.putExtra("reminder_title", item["title"])
    intent.putExtra("reminder_date", occ.isoformat())
    flags = FLAG_IMMUTABLE | (FLAG_UPDATE_CURRENT if create else FLAG_NO_CREATE)
    return PendingIntent.getBroadcast(ctx, request_code(item["id"]), intent, flags)


def schedule_item(item):
    if not ANDROID:
        return
    found = upcoming_alarm(item, datetime.now())
    if found is None:
        return
    occ, trig = found
    millis = int(trig.timestamp() * 1000)
    ctx = PythonActivity.mActivity
    am = ctx.getSystemService(Context.ALARM_SERVICE)
    pi = pending_intent(ctx, item, occ, create=True)
    if SDK_INT < 31 or can_exact_alarms():
        try:
            am.setExactAndAllowWhileIdle(0, millis, pi)
            return
        except Exception:
            pass
    am.setAndAllowWhileIdle(0, millis, pi)


def cancel_item(item):
    if not ANDROID:
        return
    ctx = PythonActivity.mActivity
    am = ctx.getSystemService(Context.ALARM_SERVICE)
    pi = pending_intent(ctx, item, date.today(), create=False)
    if pi is not None:
        am.cancel(pi)
        pi.cancel()


def can_exact_alarms():
    if not ANDROID or SDK_INT < 31:
        return True
    am = PythonActivity.mActivity.getSystemService(Context.ALARM_SERVICE)
    return bool(am.canScheduleExactAlarms())


def open_exact_alarm_settings():
    if not ANDROID:
        return
    activity = PythonActivity.mActivity
    intent = Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM)
    intent.setData(Uri.parse("package:" + activity.getPackageName()))
    activity.startActivity(intent)


# ---------- text to speech ----------

if ANDROID:
    class _InitListener(PythonJavaClass):
        __javainterfaces__ = ["android/speech/tts/TextToSpeech$OnInitListener"]
        __javacontext__ = "app"

        def __init__(self, callback):
            super().__init__()
            self.callback = callback

        @java_method("(I)V")
        def onInit(self, status):
            self.callback(status)


class Speaker:
    def __init__(self):
        self.tts = None
        self.listener = None
        self.pending = None

    def say(self, text):
        if not ANDROID:
            print(text)
            return
        self.pending = text
        if self.tts is None:
            self.listener = _InitListener(self._on_init)
            self.tts = TextToSpeech(PythonActivity.mActivity, self.listener)
        else:
            self._speak_now()

    def _on_init(self, status):
        if status == 0 and self.tts is not None:
            self.tts.setLanguage(JLocale.getDefault())
            self._speak_now()

    def _speak_now(self):
        if self.pending:
            self.tts.speak(self.pending, 0, None, "reminder")  # 0 = QUEUE_FLUSH
            self.pending = None


# ---------- UI (kv) ----------

KV = """
<Card@BoxLayout>:
    canvas.before:
        Color:
            rgba: 0.12, 0.15, 0.27, 0.95
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(20)]

<Field@TextInput>:
    multiline: False
    size_hint_y: None
    height: dp(52)
    font_size: sp(17)
    background_normal: ''
    background_active: ''
    background_disabled_normal: ''
    background_color: 0, 0, 0, 0
    foreground_color: 1, 1, 1, 1
    hint_text_color: 0.58, 0.63, 0.80, 1
    cursor_color: 0.55, 0.72, 1, 1
    padding: [dp(16), max(0, (self.height - self.line_height) / 2)]
    canvas.before:
        Color:
            rgba: 0.18, 0.22, 0.38, 1
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(14)]

<Chip@ToggleButton>:
    size_hint_y: None
    height: dp(42)
    font_size: sp(14)
    background_normal: ''
    background_down: ''
    background_color: 0, 0, 0, 0
    color: (1, 1, 1, 1) if self.state == 'down' else (0.72, 0.77, 0.92, 1)
    canvas.before:
        Color:
            rgba: (0.38, 0.40, 0.98, 1) if self.state == 'down' else (0.18, 0.22, 0.38, 1)
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(21)]

<RoundButton@Button>:
    bg: 0.38, 0.40, 0.98, 1
    font_size: sp(16)
    bold: True
    color: 1, 1, 1, 1
    background_normal: ''
    background_down: ''
    background_color: 0, 0, 0, 0
    canvas.before:
        Color:
            rgba: self.bg if self.state == 'normal' else (self.bg[0] * 0.75, self.bg[1] * 0.75, self.bg[2] * 0.75, 1)
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(16)]

<DateCard@BoxLayout>:
    title: ''
    info: ''
    badge: ''
    accent: 0.38, 0.40, 0.98, 1
    orientation: 'vertical'
    size_hint_y: None
    height: dp(128)
    padding: [dp(20), dp(14), dp(14), dp(14)]
    spacing: dp(6)
    canvas.before:
        Color:
            rgba: 0.12, 0.15, 0.27, 0.95
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(20)]
        Color:
            rgba: self.accent
        RoundedRectangle:
            pos: self.x + dp(8), self.y + dp(18)
            size: dp(5), self.height - dp(36)
            radius: [dp(3)]
    BoxLayout:
        size_hint_y: None
        height: dp(30)
        Label:
            text: root.title
            font_size: sp(19)
            bold: True
            color: 1, 1, 1, 1
            text_size: self.size
            halign: 'left'
            valign: 'middle'
            shorten: True
            shorten_from: 'right'
        Label:
            text: root.badge
            size_hint_x: None
            width: dp(110)
            font_size: sp(14)
            bold: True
            color: root.accent
            text_size: self.size
            halign: 'right'
            valign: 'middle'
    Label:
        text: root.info
        size_hint_y: None
        height: dp(22)
        font_size: sp(14)
        color: 0.68, 0.73, 0.90, 1
        text_size: self.size
        halign: 'left'
        valign: 'middle'
    BoxLayout:
        size_hint_y: None
        height: dp(38)
        spacing: dp(8)
        Widget:
        RoundButton:
            id: say_btn
            text: 'Say'
            size_hint_x: None
            width: dp(80)
            bg: 0.38, 0.40, 0.98, 1
        RoundButton:
            id: del_btn
            text: 'Delete'
            size_hint_x: None
            width: dp(90)
            bg: 0.80, 0.30, 0.40, 1

BoxLayout:
    orientation: 'vertical'
    padding: [dp(16), dp(14), dp(16), dp(10)]
    spacing: dp(12)
    canvas.before:
        Rectangle:
            pos: self.pos
            size: self.size
            texture: app.bg_texture

    BoxLayout:
        orientation: 'vertical'
        size_hint_y: None
        height: dp(70)
        Label:
            text: 'Important Dates'
            font_size: sp(28)
            bold: True
            color: 1, 1, 1, 1
            text_size: self.size
            halign: 'left'
            valign: 'bottom'
        Label:
            id: subtitle
            text: ''
            size_hint_y: None
            height: dp(24)
            font_size: sp(14)
            color: 0.72, 0.78, 1, 1
            text_size: self.size
            halign: 'left'
            valign: 'middle'

    Card:
        id: warn_card
        orientation: 'vertical'
        size_hint_y: None
        height: 0
        opacity: 0
        padding: dp(12)
        spacing: dp(8)
        Label:
            id: warn_label
            text: ''
            font_size: sp(14)
            color: 0.99, 0.76, 0.30, 1
            text_size: self.size
            halign: 'left'
            valign: 'middle'
        RoundButton:
            id: warn_btn
            text: 'Allow exact alarms'
            size_hint_y: None
            height: dp(40)
            bg: 0.85, 0.55, 0.15, 1
            on_release: app.open_exact()

    Card:
        orientation: 'vertical'
        size_hint_y: None
        height: self.minimum_height
        padding: dp(14)
        spacing: dp(10)
        Field:
            id: title_input
            hint_text: 'Name, e.g. Raghav birthday'
        Field:
            id: date_input
            hint_text: 'Date DD/MM/YYYY'
            input_type: 'number'
            on_text: app.format_date(self)
        Chip:
            id: yearly_chip
            text: 'Repeats every year'
            state: 'down'
        Label:
            text: 'Remind me'
            size_hint_y: None
            height: dp(22)
            font_size: sp(14)
            color: 0.72, 0.78, 1, 1
            text_size: self.size
            halign: 'left'
            valign: 'middle'
        GridLayout:
            id: remind_grid
            cols: 2
            size_hint_y: None
            height: dp(92)
            spacing: dp(8)
            Chip:
                text: 'On the day'
                group: 'remind'
                allow_no_selection: False
            Chip:
                text: '1 day before'
                group: 'remind'
                allow_no_selection: False
            Chip:
                text: '1 week before'
                group: 'remind'
                allow_no_selection: False
                state: 'down'
            Chip:
                text: '1 month before'
                group: 'remind'
                allow_no_selection: False
        RoundButton:
            text: 'Add date'
            size_hint_y: None
            height: dp(52)
            on_release: app.add_item()
        Label:
            id: status
            text: ''
            size_hint_y: None
            height: dp(22)
            font_size: sp(14)
            color: 0.72, 0.78, 1, 1

    ScrollView:
        bar_width: dp(3)
        GridLayout:
            id: list_box
            cols: 1
            size_hint_y: None
            height: self.minimum_height
            spacing: dp(10)
            padding: [0, 0, 0, dp(12)]
"""


def make_gradient(top, bottom):
    """Vertical gradient texture (row order in the buffer is bottom first)."""
    tex = Texture.create(size=(1, 2), colorfmt="rgba")
    buf = bytes([int(c * 255) for c in bottom] + [int(c * 255) for c in top])
    tex.blit_buffer(buf, colorfmt="rgba", bufferfmt="ubyte")
    tex.mag_filter = "linear"
    tex.min_filter = "linear"
    tex.wrap = "clamp_to_edge"
    return tex


class ImportantDatesApp(App):

    def build(self):
        Window.clearcolor = (0.05, 0.07, 0.14, 1)
        if ANDROID:
            Window.softinput_mode = "below_target"
        self.bg_texture = make_gradient((0.20, 0.14, 0.45, 1), (0.04, 0.06, 0.13, 1))
        self.store = Store(os.path.join(self.user_data_dir, DATA_FILE))
        self.speaker = Speaker()
        root = Builder.load_string(KV)
        self.ui = root.ids
        return root

    def on_start(self):
        if ANDROID and SDK_INT >= 33:
            request_permissions(["android.permission.POST_NOTIFICATIONS"])
        self.refresh()
        self.reschedule_all()

    def on_resume(self):
        self.refresh()
        self.reschedule_all()

    # --- form helpers ---

    def format_date(self, field):
        """Auto-insert slashes: 10122026 -> 10/12/2026."""
        digits = "".join(c for c in field.text if c.isdigit())[:8]
        if len(digits) > 4:
            text = f"{digits[:2]}/{digits[2:4]}/{digits[4:]}"
        elif len(digits) > 2:
            text = f"{digits[:2]}/{digits[2:]}"
        else:
            text = digits
        if text != field.text:
            field.text = text

    def selected_remind(self):
        for chip in self.ui.remind_grid.children:
            if chip.state == "down":
                return REMIND_OPTIONS[chip.text]
        return 7

    def set_status(self, text, ok=True):
        self.ui.status.text = text
        self.ui.status.color = (0.45, 0.90, 0.70, 1) if ok else (1.0, 0.55, 0.50, 1)

    def open_exact(self):
        open_exact_alarm_settings()

    # --- actions ---

    def add_item(self, *_):
        title = self.ui.title_input.text.strip()
        if not title:
            self.set_status("Enter a name first.", ok=False)
            return
        try:
            d = datetime.strptime(self.ui.date_input.text.strip(), "%d/%m/%Y").date()
        except ValueError:
            self.set_status("Use DD/MM/YYYY, e.g. 10/12/2026.", ok=False)
            return

        item = {
            "id": uuid.uuid4().hex,
            "title": title,
            "date": d.isoformat(),
            "yearly": self.ui.yearly_chip.state == "down",
            "remind": self.selected_remind(),
        }
        items = self.store.load()
        items.append(item)
        self.store.save(items)
        schedule_item(item)

        self.ui.title_input.text = ""
        self.ui.date_input.text = ""
        self.set_status(f"Saved '{title}'.")
        self.refresh()

    def delete_item(self, reminder_id):
        items = self.store.load()
        for item in items:
            if item["id"] == reminder_id:
                cancel_item(item)
        self.store.save([i for i in items if i["id"] != reminder_id])
        self.refresh()

    def reschedule_all(self):
        for item in self.store.load():
            try:
                schedule_item(item)
            except Exception as e:  # keep going if one item fails
                print("Could not schedule", item.get("title"), e)
        self.update_warning()

    def update_warning(self):
        needed = ANDROID and SDK_INT >= 31 and not can_exact_alarms()
        card = self.ui.warn_card
        if needed:
            self.ui.warn_label.text = ("Exact alarms are off, so reminders may arrive "
                                       "late. Allow 'Alarms & reminders' for this app.")
            card.height = dp(140)
            card.opacity = 1
        else:
            self.ui.warn_label.text = ""
            card.height = 0
            card.opacity = 0

    # --- list ---

    def refresh(self):
        self.update_warning()
        box = self.ui.list_box
        box.clear_widgets()
        today = date.today()
        items = self.store.load()
        items.sort(key=lambda i: next_occurrence(i, today))

        n = len(items)
        self.ui.subtitle.text = (f"{n} saved date" + ("" if n == 1 else "s")) if n \
            else "Birthdays and anniversaries"

        for item in items:
            box.add_widget(self.make_card(item, today))
        if not items:
            empty = Factory.Label(text="No dates yet. Add your first one above.",
                                  size_hint_y=None, height=dp(60), font_size=sp_text(15),
                                  color=(0.72, 0.78, 1, 1))
            box.add_widget(empty)

    def make_card(self, item, today):
        occ = next_occurrence(item, today)
        info = f"{occ:%a, %d %b %Y}" + ("  (repeats yearly)" if item.get("yearly") else "")
        card = Factory.DateCard(title=item["title"], info=info,
                                badge=when_text(occ, today),
                                accent=badge_color(occ, today))
        sentence = reminder_sentence(item["title"], occ, today)
        card.ids.say_btn.bind(on_release=lambda *_, t=sentence: self.speaker.say(t))
        card.ids.del_btn.bind(on_release=lambda *_, i=item["id"]: self.delete_item(i))
        return card


def sp_text(value):
    """Font size in sp, for code (kv uses sp() directly)."""
    from kivy.metrics import sp
    return sp(value)


if __name__ == "__main__":
    ImportantDatesApp().run()
