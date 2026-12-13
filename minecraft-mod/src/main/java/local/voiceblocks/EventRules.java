package local.voiceblocks;

import java.util.Set;
import java.util.UUID;
import java.util.function.BooleanSupplier;

/** Pure validation shared by file exchange and unit tests. */
final class EventRules {
    private EventRules() { }
    static boolean allowedMob(String id) {
        return !id.equals("minecraft:ender_dragon") && !id.equals("minecraft:player");
    }

    static boolean rollOnce(Set<UUID> visited, UUID mob, BooleanSupplier coin) {
        return visited.add(mob) && coin.getAsBoolean();
    }

    static boolean valid(String expectedSession, String actualSession, String expectedRun,
                         String actualRun, boolean enabled, int version, String eventId,
                         double expiresSeconds, long nowMillis) {
        return enabled && expectedSession.equals(actualSession) && expectedRun.equals(actualRun)
                && !expectedRun.isBlank() && version == 1 && eventId != null && !eventId.isBlank()
                && eventId.length() <= 256 && Double.isFinite(expiresSeconds)
                && expiresSeconds * 1000 > nowMillis && expiresSeconds * 1000 <= nowMillis + 15000;
    }
}
