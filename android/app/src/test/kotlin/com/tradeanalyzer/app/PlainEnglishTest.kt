package com.tradeanalyzer.app

import com.tradeanalyzer.app.data.PlainEnglish
import com.tradeanalyzer.app.data.UserProfile
import com.tradeanalyzer.app.ui.theme.ThemeMode
import org.junit.Assert.assertEquals
import org.junit.Test

class PlainEnglishTest {

    @Test
    fun marketNames_areFriendlyPlainEnglish() {
        assertEquals("Bitcoin / USD", PlainEnglish.marketName("cryBTCUSD"))
        assertEquals("EUR / USD", PlainEnglish.marketName("frxEURUSD"))
        assertEquals("Volatility 25", PlainEnglish.marketName("R_25"))
    }

    @Test
    fun shortcodeLabel_parsesDirectionAndMarket() {
        assertEquals("BUY (Up) · Bitcoin / USD", PlainEnglish.shortcodeLabel("MULTUP_CRYBTCUSD_20_100"))
        assertEquals("SELL (Down) · EUR / USD", PlainEnglish.shortcodeLabel("MULTDOWN_FRXEURUSD_15_100"))
        assertEquals("BUY (Up) · Volatility 25", PlainEnglish.shortcodeLabel("MULTUP_R_25_10_50"))
    }

    @Test
    fun exitReasons_avoidTradingJargon() {
        assertEquals("Main Profit Goal Reached", PlainEnglish.exitReason("TP2"))
        assertEquals("Safety Stop Hit", PlainEnglish.exitReason("STOP_LOSS"))
        assertEquals("Closed at Break-Even", PlainEnglish.exitReason("BREAKEVEN_SL"))
    }

    @Test
    fun themeModes_includeAutoLightDark() {
        assertEquals(listOf("Auto", "Light", "Dark"), ThemeMode.entries.map { it.label })
    }

    @Test
    fun userInitials_areGeneratedFromName() {
        val u = UserProfile(
            id = "1",
            email = "a@b.com",
            name = "Alex Rivera",
            role = "owner",
            active = true,
            riskPct = 0.5,
            executionMode = "Demo Autonomous",
            accountMode = "demo",
            derivAccountId = null,
            derivCurrency = "USD",
            derivBalance = 0.0,
            brokerConnected = false,
            telegramChatId = null,
        )
        assertEquals("AR", u.initials)
    }
}
