package org.hazardlens.app

import android.util.Log
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage

/**
 * Firebase data messages from delivery/channels.py FcmPush (Stage 37): `alert` is the signed
 * message exactly as issued, `text` the wording for display. Everything goes through
 * AlarmCenter, which checks the signature before anything is shown. A message without `alert`
 * is ignored: nothing unsigned can ring or notify.
 */
class HazardMessagingService : FirebaseMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) {
        val alert = message.data["alert"]
        if (alert == null) {
            Log.w("HazardLensAlarm", "push without a signed alert ignored")
            return
        }
        AlarmCenter.channels(this)
        AlarmCenter.handle(this, alert, message.data["text"], "firebase")
    }

    override fun onNewToken(token: String) {
        // Kept until the owner registers again from the app; the server learns it only then.
        getSharedPreferences("hazardlens", MODE_PRIVATE).edit().putString("fcm_token", token).apply()
    }
}
