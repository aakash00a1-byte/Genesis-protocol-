package io.genesis.protocol.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp

/** "GLUTEN" plus the accent dot - the same mark on every screen. */
@Composable
fun GenesisWordmark(modifier: Modifier = Modifier, size: Int = 30) {
    Row(modifier = modifier, verticalAlignment = Alignment.CenterVertically) {
        Text(
            "GLUTEN",
            style = MaterialTheme.typography.headlineMedium.copy(fontSize = size.sp()),
            color = GenesisPalette.Text,
        )
        Box(
            modifier = Modifier
                .padding(start = 6.dp)
                .size(8.dp)
                .background(GenesisPalette.Yellow, CircleShape),
        )
    }
}

@Composable
fun SectionLabel(text: String, modifier: Modifier = Modifier) {
    Text(
        text.uppercase(),
        style = MaterialTheme.typography.labelSmall,
        color = GenesisPalette.Yellow,
        modifier = modifier,
    )
}

@Composable
fun GenesisTextField(
    value: String,
    onValueChange: (String) -> Unit,
    label: String,
    modifier: Modifier = Modifier,
    keyboardType: KeyboardType = KeyboardType.Text,
    imeAction: ImeAction = ImeAction.Next,
    secret: Boolean = false,
) {
    OutlinedTextField(
        value = value,
        onValueChange = onValueChange,
        label = { Text(label) },
        singleLine = true,
        visualTransformation = if (secret) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(
            keyboardType = keyboardType,
            imeAction = imeAction,
        ),
        shape = RoundedCornerShape(12.dp),
        colors = OutlinedTextFieldDefaults.colors(
            focusedBorderColor = GenesisPalette.Purple,
            unfocusedBorderColor = GenesisPalette.Border,
            focusedLabelColor = GenesisPalette.PurpleSoft,
            unfocusedLabelColor = GenesisPalette.TextMuted,
            cursorColor = GenesisPalette.Yellow,
            focusedTextColor = GenesisPalette.Text,
            unfocusedTextColor = GenesisPalette.Text,
            focusedContainerColor = GenesisPalette.Surface,
            unfocusedContainerColor = GenesisPalette.Surface,
        ),
        modifier = modifier.fillMaxWidth(),
    )
}

@Composable
fun PrimaryButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    loading: Boolean = false,
) {
    Button(
        onClick = onClick,
        enabled = enabled && !loading,
        shape = RoundedCornerShape(12.dp),
        colors = ButtonDefaults.buttonColors(
            containerColor = GenesisPalette.Purple,
            contentColor = GenesisPalette.OnPurple,
            disabledContainerColor = GenesisPalette.SurfaceHigh,
            disabledContentColor = GenesisPalette.TextMuted,
        ),
        modifier = modifier.fillMaxWidth().height(50.dp),
    ) {
        if (loading) {
            CircularProgressIndicator(
                modifier = Modifier.size(18.dp),
                strokeWidth = 2.dp,
                color = GenesisPalette.OnPurple,
            )
        } else {
            Text(text, fontWeight = FontWeight.SemiBold)
        }
    }
}

@Composable
fun AccentTextButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier) {
    TextButton(
        onClick = onClick,
        colors = ButtonDefaults.textButtonColors(contentColor = GenesisPalette.Yellow),
        modifier = modifier,
    ) {
        Text(text, style = MaterialTheme.typography.bodySmall)
    }
}

/** A bordered card - the only container shape used in this app. */
@Composable
fun GenesisCard(
    modifier: Modifier = Modifier,
    accent: Boolean = false,
    content: @Composable () -> Unit,
) {
    androidx.compose.material3.Surface(
        color = GenesisPalette.Surface,
        shape = RoundedCornerShape(16.dp),
        border = BorderStroke(
            1.dp,
            if (accent) GenesisPalette.PurpleDeep else GenesisPalette.Border,
        ),
        modifier = modifier.fillMaxWidth(),
        content = content,
    )
}

private fun Int.sp() = androidx.compose.ui.unit.TextUnit(
    this.toFloat(),
    androidx.compose.ui.unit.TextUnitType.Sp,
)
