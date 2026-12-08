package org.hazardlens.core

import java.util.Base64
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer

/** Ed25519 checks, as alerts/keys.py `verify`: false on any bad key, signature or encoding. */
object Signatures {
    fun verify(publicB64: String, body: JsonObject): Boolean = try {
        val sig = (body["signature"] as? JsonPrimitive)?.takeIf { it.isString }?.content ?: ""
        val key = Ed25519PublicKeyParameters(Base64.getDecoder().decode(publicB64), 0)
        val signer = Ed25519Signer()
        signer.init(false, key)
        val msg = Canonical.bytes(body)
        signer.update(msg, 0, msg.size)
        signer.verifySignature(Base64.getDecoder().decode(sig))
    } catch (e: IllegalArgumentException) {
        false
    } catch (e: IndexOutOfBoundsException) {
        false
    }
}
