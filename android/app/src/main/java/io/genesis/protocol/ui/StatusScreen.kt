package io.genesis.protocol.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.genesis.protocol.StatusEntry
import io.genesis.protocol.StatusSection

/** Live values read from the backend - never a hardcoded status line. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun StatusScreen(
    sections: List<StatusSection>,
    busy: Boolean,
    error: String?,
    onRefresh: () -> Unit,
    onSignOut: () -> Unit,
) {
    Scaffold(
        containerColor = GenesisPalette.Background,
        topBar = {
            TopAppBar(
                title = { GenesisWordmark(size = 18) },
                actions = {
                    AccentTextButton("Refresh", onRefresh)
                    AccentTextButton("Sign out", onSignOut)
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = GenesisPalette.Background,
                    titleContentColor = GenesisPalette.Text,
                ),
            )
        },
    ) { padding ->
        when {
            busy && sections.isEmpty() -> Column(
                modifier = Modifier.fillMaxSize().padding(padding),
                verticalArrangement = Arrangement.Center,
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                CircularProgressIndicator(color = GenesisPalette.Purple, strokeWidth = 2.dp)
            }

            else -> LazyColumn(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(padding)
                    .background(GenesisPalette.Background),
                verticalArrangement = Arrangement.spacedBy(18.dp),
            ) {
                if (error != null) {
                    item {
                        Text(
                            error,
                            color = GenesisPalette.Danger,
                            style = MaterialTheme.typography.bodySmall,
                            modifier = Modifier.padding(horizontal = 18.dp),
                        )
                    }
                }
                items(sections) { section -> SectionBlock(section) }
            }
        }
    }
}

@Composable
private fun SectionBlock(section: StatusSection) {
    Column(modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
        SectionLabel(section.title)
        Column(modifier = Modifier.padding(top = 8.dp)) {
            GenesisCard(accent = section.title == "Admin") {
                Column(modifier = Modifier.padding(horizontal = 16.dp, vertical = 12.dp)) {
                    section.entries.forEachIndexed { index, entry ->
                        if (index > 0) Spacer8()
                        EntryRow(entry)
                    }
                }
            }
        }
    }
}

@Composable
private fun Spacer8() {
    androidx.compose.foundation.layout.Spacer(Modifier.padding(top = 6.dp))
}

@Composable
private fun EntryRow(entry: StatusEntry) {
    Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(
            entry.label,
            style = MaterialTheme.typography.bodySmall,
            color = GenesisPalette.TextMuted,
            modifier = Modifier.weight(1f),
        )
        Text(
            entry.value,
            style = MonoValue,
            textAlign = TextAlign.End,
            modifier = Modifier.padding(start = 12.dp),
        )
    }
}
