package local.voiceblocks;

import org.junit.jupiter.api.Test;
import java.util.List;
import static org.junit.jupiter.api.Assertions.*;

class EventRulesTest {
    @Test void overlappingPlayersCannotRerollAMiss() {
        var seen = new java.util.HashSet<java.util.UUID>();
        var first = new java.util.UUID(0, 1);
        var second = new java.util.UUID(0, 2);
        assertFalse(EventRules.rollOnce(seen, first, () -> false));
        assertFalse(EventRules.rollOnce(seen, first, () -> fail("duplicate roll")));
        assertTrue(EventRules.rollOnce(seen, second, () -> true));
        assertFalse(EventRules.rollOnce(seen, second, () -> fail("duplicate removal")));
        assertTrue(EventRules.rollOnce(new java.util.HashSet<>(), first, () -> true));
    }

    @Test void neverTargetPlayersOrEnderDragon() {
        assertFalse(EventRules.allowedMob("minecraft:ender_dragon"));
        assertFalse(EventRules.allowedMob("minecraft:player"));
        assertTrue(EventRules.allowedMob("minecraft:enderman"));
    }

    @Test void scansFootingFirstAndCoversEachHeightOnceEvenAtWorldLimits() {
        for (int first : new int[]{-64, -63, 63, 318, 319}) {
            boolean[] seen = new boolean[384];
            for (int layer = 0; layer < seen.length; layer++) {
                int y = VoiceBlocksMod.layerY(first, -64, 319, layer);
                if (layer == 0) assertEquals(first, y);
                if (layer == 1 && first < 319) assertEquals(first + 1, y);
                assertFalse(seen[y + 64]);
                seen[y + 64] = true;
            }
        }
    }
    @Test void validCurrentEvent() {
        assertTrue(EventRules.valid("world", "world", "run", "run", true, 1, "event", 1010, 1000000));
    }
    @Test void wrongWorldRejected() {
        assertFalse(EventRules.valid("new", "old", "run", "run", true, 1, "event", 1010, 1000000));
    }
    @Test void stoppedOrPreviousRunRejected() {
        assertFalse(EventRules.valid("world", "world", "new", "old", true, 1, "event", 1010, 1000000));
        assertFalse(EventRules.valid("world", "world", "run", "run", false, 1, "event", 1010, 1000000));
    }
    @Test void expiredOrFarFutureRejected() {
        for (double expires : new double[]{999, 1000, 2000, Double.NaN, Double.POSITIVE_INFINITY})
            assertFalse(EventRules.valid("world", "world", "run", "run", true, 1, "event", expires, 1000000));
    }
    @Test void invalidProtocolRejected() {
        assertFalse(EventRules.valid("w", "w", "r", "r", true, 2, "event", 1010, 1000000));
        assertFalse(EventRules.valid("w", "w", "r", "r", true, 1, "", 1010, 1000000));
    }
    @Test void groupHashMatchesPythonAndIsOrderIndependent() throws Exception {
        assertEquals("blocks_3ed6e059c9eb1176", VoiceBlocksMod.groupId(List.of("minecraft:stone", "minecraft:cobblestone")));
        assertEquals(VoiceBlocksMod.groupId(List.of("minecraft:stone", "minecraft:cobblestone")),
                VoiceBlocksMod.groupId(List.of("minecraft:cobblestone", "minecraft:stone", "minecraft:stone")));
    }
}
