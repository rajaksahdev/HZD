package org.hazardlens.app

import android.util.Log
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage

/**
 * Firebase data messages from delivery/channels.py FcmPush (Stage 37, and the region broadcast of
 * Stage 38): `alert` is the signed message exactly as issued, the text fields the wording.
 * Everything goes through AlarmCenter, which checks the signature before anything is shown, then
 * filters by this phone's own wards. A message without `alert`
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
        // A region broadcast (Stage 38) carries text_en, text_hi, ...; a direct message `text`.
        val lang = getSharedPreferences("hazardlens", MODE_PRIVATE).getString("lang", "en")
        val text = message.data["text_$lang"] ?: message.data["text_en"] ?: message.data["text"]
        AlarmCenter.handle(this, alert, text, if (message.from?.startsWith("/topics/") == true) "region" else "firebase")
    }

    override fun onNewToken(token: String) {
        // Kept until the owner registers again from the app; the server learns it only then.
        getSharedPreferences("hazardlens", MODE_PRIVATE).edit().putString("fcm_token", token).apply()
    }
}
