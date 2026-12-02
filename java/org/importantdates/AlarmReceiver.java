package org.importantdates;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;
import android.util.Log;

import java.text.SimpleDateFormat;
import java.util.Calendar;
import java.util.Locale;

public class AlarmReceiver extends BroadcastReceiver {

    private static final String TAG = "ImportantDatesAlarm";

    // New channel id: Android freezes a channel's sound after creation, so the
    // louder alarm sound needs a fresh channel (the old "dates" one stays quiet).
    private static final String CHANNEL_ID = "dates_alarm";

    private static final long[] VIBRATION = {0, 700, 300, 700, 300, 700};

    private static Uri alarmSound() {
        Uri u = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM);
        if (u == null) u = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
        return u;
    }

    private static int safeId(String a, String b) {
        return (a + "|" + b).hashCode() & 0x7fffffff;
    }

    /** "is today" / "is tomorrow" / "is in 5 days" plus the full date. */
    private static String message(String title, String iso) {
        try {
            int y = Integer.parseInt(iso.substring(0, 4));
            int m = Integer.parseInt(iso.substring(5, 7));
            int d = Integer.parseInt(iso.substring(8, 10));

            Calendar occ = Calendar.getInstance();
            occ.clear();
            occ.set(y, m - 1, d);

            Calendar today = Calendar.getInstance();
            today.set(Calendar.HOUR_OF_DAY, 0);
            today.set(Calendar.MINUTE, 0);
            today.set(Calendar.SECOND, 0);
            today.set(Calendar.MILLISECOND, 0);

            long days = Math.round(
                    (occ.getTimeInMillis() - today.getTimeInMillis()) / 86400000.0);

            String when;
            if (days <= 0) when = "is today";
            else if (days == 1) when = "is tomorrow";
            else when = "is in " + days + " days";

            String pretty = new SimpleDateFormat("EEE d MMM yyyy",
                    Locale.getDefault()).format(occ.getTime());
            return title + " " + when + " (" + pretty + ")";
        } catch (Exception e) {
            return title + (iso.isEmpty() ? "" : " - " + iso);
        }
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || !ReminderScheduler.ACTION_REMINDER.equals(intent.getAction())) return;

        String id = intent.getStringExtra("reminder_id");
        String title = intent.getStringExtra("reminder_title");
        String date = intent.getStringExtra("reminder_date");
        if (title == null || title.trim().isEmpty()) title = "Important date";
        if (date == null) date = "";

        // Re-arm next year's alarm first, so it happens even if the
        // notification below is skipped (e.g. permission denied).
        try {
            ReminderScheduler.rearmYearly(context, id, date);
        } catch (Exception e) {
            Log.e(TAG, "Yearly re-arm failed", e);
        }

        NotificationManager nm = (NotificationManager)
                context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;

        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel channel = new NotificationChannel(
                    CHANNEL_ID, "Reminders (alarm sound)", NotificationManager.IMPORTANCE_HIGH);
            channel.setDescription("Loud reminders for your important dates");

            AudioAttributes attrs = new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build();
            channel.setSound(alarmSound(), attrs); // plays on the ALARM volume
            channel.enableVibration(true);
            channel.setVibrationPattern(VIBRATION);
            channel.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
            nm.createNotificationChannel(channel);
        }

        if (Build.VERSION.SDK_INT >= 33 &&
                context.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)
                        != PackageManager.PERMISSION_GRANTED) {
            Log.w(TAG, "POST_NOTIFICATIONS not granted; notification skipped");
            return;
        }

        Intent open = context.getPackageManager()
                .getLaunchIntentForPackage(context.getPackageName());
        PendingIntent content = null;
        if (open != null) {
            open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            content = PendingIntent.getActivity(context, 0, open,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        }

        String text = message(title, date);

        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(context, CHANNEL_ID)
                : new Notification.Builder(context);

        builder.setSmallIcon(context.getApplicationInfo().icon)
                .setContentTitle("Reminder: " + title)
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text))
                .setCategory(Notification.CATEGORY_REMINDER)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setAutoCancel(true)
                .setPriority(Notification.PRIORITY_HIGH);

        if (Build.VERSION.SDK_INT < 26) {
            builder.setSound(alarmSound(), AudioManager.STREAM_ALARM)
                    .setVibrate(VIBRATION);
        }

        if (content != null) builder.setContentIntent(content);

        nm.notify(safeId(title, date), builder.build());
    }
}
