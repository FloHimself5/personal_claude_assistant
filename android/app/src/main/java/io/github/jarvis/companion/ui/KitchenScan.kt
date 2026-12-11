package io.github.jarvis.companion.ui

import io.github.jarvis.companion.R
import androidx.compose.ui.res.stringResource
import android.content.Context
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import io.github.jarvis.companion.data.KitchenFormat
import io.github.jarvis.companion.data.PurchaseItem

/**
 * Google's Play-services code scanner (own UI, no camera permission). Returns a launcher; each hit goes to
 * [onCode]. Cancel does nothing; a failure (e.g. module not yet downloaded) shows a toast-like error.
 */
@Composable
fun rememberBarcodeScanner(onCode: (String) -> Unit): () -> Unit {
    val ctx = LocalContext.current
    return remember(ctx) { { startScan(ctx, onCode) } }
}

private fun startScan(ctx: Context, onCode: (String) -> Unit) {
    val opts = GmsBarcodeScannerOptions.Builder()
        .setBarcodeFormats(Barcode.FORMAT_EAN_13, Barcode.FORMAT_EAN_8, Barcode.FORMAT_UPC_A, Barcode.FORMAT_UPC_E)
        .enableAutoZoom()
        .build()
    GmsBarcodeScanning.getClient(ctx, opts).startScan()
        .addOnSuccessListener { b -> b.rawValue?.takeIf { it.isNotBlank() }?.let(onCode) }
        .addOnFailureListener { _ ->
            android.widget.Toast.makeText(ctx, ctx.getString(R.string.kt_scanner_unavailable), android.widget.Toast.LENGTH_LONG).show()
        }
}

/** Confirm one scanned product: name (typed for unknown barcodes), qty and unit, then add or add & scan next. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ScanConfirmSheet(c: ScanCandidate, kitchen: KitchenController, scanNext: () -> Unit) {
    ModalBottomSheet(onDismissRequest = kitchen::skipCandidate, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            MonoLabel(stringResource(R.string.ui_barcode, c.barcode))
            if (c.looking) {
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    CircularProgressIndicator(Modifier.padding(4.dp), color = Jarvis.Accent)
                    Text(stringResource(R.string.ui_looking_up), color = Jarvis.TextMuted)
                }
                return@Column
            }
            val hit = c.hit
            // Keyed by barcode so the next scan starts fresh.
            var name by rememberSaveable(c.barcode) { mutableStateOf(hit?.name.orEmpty()) }
            var qty by rememberSaveable(c.barcode) { mutableStateOf(if (hit?.packQty != null) "1" else "") }
            var unit by rememberSaveable(c.barcode) { mutableStateOf("") }
            val info = when {
                hit?.found == true -> listOfNotNull(
                    hit.brand,
                    hit.quantity ?: hit.packQty?.let { KitchenFormat.qty(it, hit.packUnit) },
                ).joinToString(" · ").ifEmpty { stringResource(R.string.kt_known_product) }
                hit != null -> stringResource(R.string.kt_unknown_product)
                else -> stringResource(R.string.kt_lookup_failed)
            }
            Text(info, style = MaterialTheme.typography.bodySmall, color = if (hit?.found == true) Jarvis.TextMuted else Jarvis.Warn)
            OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(R.string.ui_name)) }, singleLine = true)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                val qtyHint = if (hit?.packQty != null) stringResource(R.string.kt_packs) else stringResource(R.string.ui_qty)
                OutlinedTextField(qty, { qty = it }, Modifier.weight(1f), label = { Text(qtyHint) }, singleLine = true)
                OutlinedTextField(unit, { unit = it }, Modifier.weight(1f), label = { Text(stringResource(R.string.ui_unit_optional)) }, singleLine = true)
            }
            val item = { PurchaseItem(name.trim(), c.barcode, KitchenFormat.parseQty(qty), unit.ifBlank { null }) }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(bottom = 16.dp)) {
                Pill(stringResource(R.string.ui_add_scan_next), strong = true, enabled = name.isNotBlank()) { kitchen.confirm(item()); scanNext() }
                Pill(stringResource(R.string.ui_add), enabled = name.isNotBlank()) { kitchen.confirm(item()) }
                Pill(stringResource(R.string.live_skip)) { kitchen.skipCandidate() }
            }
        }
    }
}
