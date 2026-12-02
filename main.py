"""Important Dates: reminders for birthdays and anniversaries (Kivy + Android)."""
import calendar
import hashlib
import json
import os
import uuid
from datetime import date, datetime, time, timedelta

from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.checkbox import CheckBox
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.textinput import TextInput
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

# Matches the Java side: AlarmManager flags, PendingIntent.FLAG_*
FLAG_UPDATE_CURRENT = 134217728
FLAG_NO_CREATE = 536870912
FLAG_IMMUTABLE = 67108864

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


# ---------- UI ----------

def wrap_width(label):
    label.bind(width=lambda w, _: setattr(w, "text_size", (w.width, None)))


class ImportantDatesApp(App):

    def build(self):
        self.store = Store(os.path.join(self.user_data_dir, DATA_FILE))
        self.speaker = Speaker()

        root = BoxLayout(orientation="vertical", padding=12, spacing=8)
        root.add_widget(Label(text="Important Dates", font_size="22sp", bold=True,
                              size_hint_y=None, height=44))

        # Exact-alarm warning (Android 12+), hidden until needed
        self.warn_label = Label(text="", color=(0.95, 0.4, 0.3, 1),
                                size_hint_y=None, height=0)
        wrap_width(self.warn_label)
        self.warn_btn = Button(text="Allow exact alarms", size_hint_y=None,
                               height=0, opacity=0, disabled=True,
                               on_release=lambda *_: open_exact_alarm_settings())
        root.add_widget(self.warn_label)
        root.add_widget(self.warn_btn)

        # Entry form
        self.title_input = TextInput(hint_text="Name, e.g. Raghav birthday",
                                     multiline=False, size_hint_y=None, height=52)
        self.date_input = TextInput(hint_text="Date DD/MM/YYYY",
                                    multiline=False, size_hint_y=None, height=52)
        root.add_widget(self.title_input)
        root.add_widget(self.date_input)

        yearly_row = BoxLayout(size_hint_y=None, height=44, spacing=8)
        self.yearly_cb = CheckBox(active=True, size_hint_x=None, width=44)
        lbl = Label(text="Repeats every year", halign="left")
        wrap_width(lbl)
        yearly_row.add_widget(lbl)
        yearly_row.add_widget(self.yearly_cb)
        root.add_widget(yearly_row)

        remind_row = BoxLayout(size_hint_y=None, height=44, spacing=8)
        lbl = Label(text="Remind", halign="left")
        wrap_width(lbl)
        remind_row.add_widget(lbl)
        self.remind_spinner = Spinner(text="1 week before",
                                      values=list(REMIND_OPTIONS),
                                      size_hint_x=None, width=220)
        remind_row.add_widget(self.remind_spinner)
        root.add_widget(remind_row)

        root.add_widget(Button(text="Add date", size_hint_y=None, height=48,
                               on_release=self.add_item))
        self.status = Label(text="", size_hint_y=None, height=28)
        root.add_widget(self.status)

        # List of saved dates
        scroll = ScrollView()
        self.list_box = GridLayout(cols=1, size_hint_y=None, spacing=6)
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        scroll.add_widget(self.list_box)
        root.add_widget(scroll)

        return root

    def on_start(self):
        if ANDROID and SDK_INT >= 33:
            request_permissions(["android.permission.POST_NOTIFICATIONS"])
        self.refresh()
        self.reschedule_all()

    def on_resume(self):
        self.refresh()
        self.reschedule_all()

    # --- actions ---

    def add_item(self, *_):
        title = self.title_input.text.strip()
        if not title:
            self.status.text = "Enter a name first."
            return
        try:
            d = datetime.strptime(self.date_input.text.strip(), "%d/%m/%Y").date()
        except ValueError:
            self.status.text = "Use DD/MM/YYYY, e.g. 10/12/2026."
            return

        item = {
            "id": uuid.uuid4().hex,
            "title": title,
            "date": d.isoformat(),
            "yearly": bool(self.yearly_cb.active),
            "remind": REMIND_OPTIONS[self.remind_spinner.text],
        }
        items = self.store.load()
        items.append(item)
        self.store.save(items)
        schedule_item(item)

        self.title_input.text = ""
        self.date_input.text = ""
        self.status.text = f"Saved '{title}'."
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
        if needed:
            self.warn_label.text = ("Exact alarms are off. Reminders may arrive late. "
                                    "Allow 'Alarms & reminders' for this app.")
            self.warn_label.height = 56
            self.warn_btn.height = 44
            self.warn_btn.opacity = 1
            self.warn_btn.disabled = False
        else:
            self.warn_label.text = ""
            self.warn_label.height = 0
            self.warn_btn.height = 0
            self.warn_btn.opacity = 0
            self.warn_btn.disabled = True

    # --- list ---

    def refresh(self):
        self.update_warning()
        self.list_box.clear_widgets()
        today = date.today()
        items = self.store.load()
        items.sort(key=lambda i: next_occurrence(i, today))
        for item in items:
            self.list_box.add_widget(self.make_row(item, today))
        if not items:
            self.list_box.add_widget(Label(text="No dates yet.", size_hint_y=None, height=40))

    def make_row(self, item, today):
        occ = next_occurrence(item, today)
        status = f"{when_text(occ, today)} ({occ:%d %b %Y})"

        row = BoxLayout(size_hint_y=None, height=64, spacing=6)
        info = Label(text=f"[b]{item['title']}[/b]\n{status}", markup=True,
                     halign="left")
        wrap_width(info)
        row.add_widget(info)

        sentence = reminder_sentence(item["title"], occ, today)
        row.add_widget(Button(text="Say", size_hint_x=None, width=64,
                              on_release=lambda *_, t=sentence: self.speaker.say(t)))
        row.add_widget(Button(text="Delete", size_hint_x=None, width=80,
                              on_release=lambda *_, i=item["id"]: self.delete_item(i)))
        return row


if __name__ == "__main__":
    ImportantDatesApp().run()
