package io.github.jarvis.companion.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.data.MoneyFormat
import io.github.jarvis.companion.data.ReceiptCardData
import io.github.jarvis.companion.data.ReceiptCardLogic

/** A synced shop receipt as a card: store and date, item rows (qty, price), divider, total. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ReceiptCardSheet(r: ReceiptCardData, close: () -> Unit) {
    ModalBottomSheet(onDismissRequest = close, containerColor = Jarvis.Panel) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 4.dp)) {
            GlassCard(Modifier.fillMaxWidth().padding(bottom = 32.dp)) {
                Text(r.store, style = MaterialTheme.typography.titleLarge, color = Jarvis.Text)
                Text(MoneyFormat.date(r.date) + " · " + stringResource(R.string.ui_receipt_items_count, r.items.size), color = Jarvis.TextMuted, style = MaterialTheme.typography.bodyMedium)
                HorizontalDivider(Modifier.padding(vertical = 10.dp), color = Jarvis.BorderSoft)
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    r.items.forEach { i ->
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            Column(Modifier.weight(1f)) {
                                Text(i.name, color = Jarvis.Text, style = MaterialTheme.typography.bodyMedium)
                                ReceiptCardLogic.qtyLine(i, r.currency)?.let { Text(it, color = Jarvis.TextMuted, style = Tnum.merge(MaterialTheme.typography.bodySmall)) }
                            }
                            Text(MoneyFormat.cents(i.totalCents, r.currency), color = Jarvis.Text, style = Tnum)
                        }
                    }
                }
                HorizontalDivider(Modifier.padding(vertical = 10.dp), color = Jarvis.BorderSoft)
                Row(Modifier.fillMaxWidth()) {
                    Text(stringResource(R.string.ui_receipt_total), Modifier.weight(1f), color = Jarvis.Text, style = MaterialTheme.typography.titleMedium)
                    Text(MoneyFormat.cents(r.totalCents, r.currency), color = Jarvis.Accent, style = Tnum.merge(MaterialTheme.typography.titleMedium))
                }
            }
        }
    }
}
