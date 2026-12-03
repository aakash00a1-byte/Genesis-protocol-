package io.genesis.protocol.ui

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * The chat bubble renders raw text, so markdown markers have to be stripped -
 * but only the ones that are really markdown. Every "leaves alone" case below
 * is text a blanket `replace("*", "")` used to damage.
 */
class PlainTextTest {

    @Test
    fun `strips bold asterisks`() {
        assertEquals("Runtime: 3 providers", plainText("**Runtime:** 3 providers"))
    }

    @Test
    fun `strips single asterisk emphasis`() {
        assertEquals("the answer is 2", plainText("the *answer* is 2"))
    }

    @Test
    fun `strips underscore emphasis`() {
        assertEquals("emphasis and more", plainText("_emphasis_ and _more_"))
    }

    @Test
    fun `strips double underscore emphasis`() {
        assertEquals("important note", plainText("__important note__"))
    }

    @Test
    fun `strips atx headings`() {
        assertEquals("Runtime\nbody", plainText("# Runtime\nbody"))
        assertEquals("Deeper heading", plainText("### Deeper heading"))
    }

    @Test
    fun `strips inline code backticks and keeps the code`() {
        assertEquals("run python3 app.py now", plainText("run `python3 app.py` now"))
    }

    @Test
    fun `drops code fences and keeps the code`() {
        assertEquals("print(1)\nprint(2)", plainText("```python\nprint(1)\nprint(2)\n```"))
    }

    @Test
    fun `strips blockquote markers`() {
        assertEquals("quoted line", plainText("> quoted line"))
    }

    @Test
    fun `leaves snake_case alone`() {
        val text = "the column user_id and the file agent_loop.py"
        assertEquals(text, plainText(text))
    }

    @Test
    fun `leaves dunder identifiers alone`() {
        val text = "override __init__ and __repr__ on the class"
        assertEquals(text, plainText(text))
    }

    @Test
    fun `leaves arithmetic alone`() {
        assertEquals("2 * 3 * 4 = 24", plainText("2 * 3 * 4 = 24"))
        assertEquals("a*b*c", plainText("a*b*c"))
    }

    @Test
    fun `leaves star args alone`() {
        assertEquals("call with *args and **kwargs", plainText("call with *args and **kwargs"))
    }

    @Test
    fun `leaves ordinary prose untouched`() {
        val text = "Casimir effect ek quantum vacuum phenomenon hai, 1948 mein predict hua."
        assertEquals(text, plainText(text))
    }

    @Test
    fun `handles a realistic mixed reply`() {
        val raw = "## Summary\n\n**1 + 1 = 2** hai.\n\n- *calculator* se verify kiya\n- `tools_used` = calculator"
        val expected = "Summary\n\n1 + 1 = 2 hai.\n\n- calculator se verify kiya\n- tools_used = calculator"
        assertEquals(expected, plainText(raw))
    }

    @Test
    fun `is idempotent`() {
        val once = plainText("**bold** and _em_ and `code`")
        assertEquals(once, plainText(once))
    }

    @Test
    fun `empty and plain strings survive`() {
        assertEquals("", plainText(""))
        assertEquals("hello", plainText("hello"))
    }
}
