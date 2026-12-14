package local.voiceblocks;

import com.google.gson.*;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerLifecycleEvents;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerTickEvents;
import net.fabricmc.loader.api.FabricLoader;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.entity.EntitySpawnReason;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.Mob;
import net.minecraft.world.entity.MobCategory;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.*;
import java.net.URI;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.*;

/** Host-game mod: large terrain removal driven by a localhost WebSocket. */
public final class VoiceBlocksMod implements ModInitializer {
    private static final Logger LOG = LoggerFactory.getLogger("voiceblocks");
    private static final Gson GSON = new GsonBuilder().setPrettyPrinting().create();
    private volatile Session current;
    private Config config;
    private Map<String, Set<Block>> groups;
    private final Map<String, MobKinds> mobGroups = new HashMap<>();

    static final class Config {
        String websocketUrl = "ws://127.0.0.1:8765/ws";
        int radius = 16;
        int checksPerTick = 80000;
        int changesPerTick = 5000;
    }

    @Override public void onInitialize() {
        try {
            Path path = FabricLoader.getInstance().getConfigDir().resolve("voiceblocks.json");
            config = Files.exists(path) ? GSON.fromJson(Files.readString(path), Config.class) : new Config();
            if (config == null) throw new IOException("Empty config");
            config.radius = Math.clamp(config.radius, 1, 64);
            config.checksPerTick = Math.clamp(config.checksPerTick, 100, 1000000);
            config.changesPerTick = Math.clamp(config.changesPerTick, 1, 100000);
            URI uri = URI.create(config.websocketUrl);
            if (!"ws".equals(uri.getScheme()) || !Set.of("127.0.0.1", "localhost").contains(uri.getHost()))
                throw new IOException("Use localhost WebSocket URL");
            if (!Files.exists(path)) Files.writeString(path, GSON.toJson(config), StandardOpenOption.CREATE_NEW);
        } catch (Exception e) {
            LOG.error("VoiceBlocks disabled: invalid config ({})", e.getClass().getSimpleName()); return;
        }
        ServerLifecycleEvents.SERVER_STARTED.register(server -> {
            if (server.isDedicatedServer()) return;
            try {
                groups = loadGroups();
                Session s = new Session(server);
                current = s;
                s.start();
                LOG.info("VoiceBlocks: radius {}, FULL WORLD HEIGHT, all players. Discord /start enables the game.", config.radius);
            } catch (Exception e) { LOG.error("VoiceBlocks startup failed ({})", e.getClass().getSimpleName()); }
        });
        ServerTickEvents.END_SERVER_TICK.register(server -> {
            Session s = current; if (s != null && s.server == server) s.tick();
        });
        ServerLifecycleEvents.SERVER_STOPPING.register(server -> {
            Session s = current; if (s != null && s.server == server) { current = null; s.close(); }
        });
    }

    private Map<String, Set<Block>> loadGroups() throws Exception {
        JsonObject definitions;
        try (InputStream in = getClass().getResourceAsStream("/voiceblocks-groups.json")) {
            if (in == null) throw new IOException("Missing groups");
            definitions = JsonParser.parseReader(new InputStreamReader(in, StandardCharsets.UTF_8)).getAsJsonObject();
        }
        Map<String, Set<Block>> result = new HashMap<>();
        for (JsonElement raw : definitions.getAsJsonArray("voiceCommands")) {
            JsonObject entry = raw.getAsJsonObject();
            if (entry.has("mobs")) {
                List<String> ids = new ArrayList<>();
                for (JsonElement id : entry.getAsJsonArray("mobs")) ids.add(id.getAsString());
                String group = entry.has("id") ? entry.get("id").getAsString()
                    : ids.size() == 1 ? "mob_" + ids.get(0) : "mobs_" + groupId(ids).substring("blocks_".length());
                Set<EntityType<?>> friendly = new HashSet<>(), hostile = new HashSet<>();
                for (String id : ids) {
                    Identifier key = Identifier.parse(id);
                    if (!BuiltInRegistries.ENTITY_TYPE.containsKey(key) || !EventRules.allowedMob(key.toString())) {
                        LOG.warn("Unknown or protected mob skipped: {}", key);
                        continue;
                    }
                    EntityType<?> type = BuiltInRegistries.ENTITY_TYPE.getValue(key);
                    (type.getCategory() == MobCategory.MONSTER ? hostile : friendly).add(type);
                }
                if ((!friendly.isEmpty() || !hostile.isEmpty())
                        && mobGroups.put(group, new MobKinds(Set.copyOf(friendly), Set.copyOf(hostile))) != null)
                    throw new IOException("Duplicate group");
                continue;
            }
            SortedSet<String> ids = new TreeSet<>();
            for (JsonElement id : entry.getAsJsonArray("blocks")) ids.add(id.getAsString());
            String group = entry.has("id") ? entry.get("id").getAsString() : groupId(ids);
            Set<Block> blocks = new HashSet<>();
            for (String id : ids) {
                Identifier key = Identifier.parse(id);
                if (!BuiltInRegistries.BLOCK.containsKey(key)) { LOG.warn("Unknown block skipped: {}", id); continue; }
                Block block = BuiltInRegistries.BLOCK.getValue(key);
                if (block != Blocks.AIR) blocks.add(block);
            }
            if (result.put(group, Set.copyOf(blocks)) != null) throw new IOException("Duplicate group");
        }
        return result;
    }

    static String groupId(Collection<String> ids) throws Exception {
        byte[] hash = MessageDigest.getInstance("SHA-256").digest(String.join("\n", new TreeSet<>(ids)).getBytes(StandardCharsets.UTF_8));
        return "blocks_" + HexFormat.of().formatHex(hash).substring(0, 16);
    }

    final class Session implements WebSocket.Listener, AutoCloseable {
        final MinecraftServer server;
        final String id = UUID.randomUUID().toString();
        final ArrayBlockingQueue<Event> incoming = new ArrayBlockingQueue<>(100);
        final Deque<Job> jobs = new ArrayDeque<>();
        final Map<String, Long> seen = new HashMap<>(); // WebSocket callback thread
        final ScheduledExecutorService io = Executors.newSingleThreadScheduledExecutor(r -> {
            Thread t = new Thread(r, "voiceblocks-websocket"); t.setDaemon(true); return t;
        });
        final HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).executor(io).build();
        final StringBuilder text = new StringBuilder();
        volatile WebSocket socket;
        volatile boolean closed, connecting, enabled;
        volatile String runId = "";
        String tickRunId = "";
        CompletableFuture<?> outbound = CompletableFuture.completedFuture(null);

        Session(MinecraftServer server) { this.server = server; }
        void start() {
            io.scheduleWithFixedDelay(() -> {
                if (closed || socket != null || connecting) return;
                connecting = true;
                client.newWebSocketBuilder().connectTimeout(Duration.ofSeconds(3))
                    .buildAsync(URI.create(config.websocketUrl), this)
                    .whenComplete((ws, error) -> { connecting = false; if (error != null) enabled = false; });
            }, 0, 2, TimeUnit.SECONDS);
        }
        @Override public void onOpen(WebSocket ws) {
            if (closed) { ws.abort(); return; }
            socket = ws; enabled = false;
            synchronized (this) { outbound = CompletableFuture.completedFuture(null); }
            JsonObject hello = new JsonObject(); hello.addProperty("type", "hello"); hello.addProperty("version", 1); hello.addProperty("session", id);
            send(hello);
            ws.request(1);
            LOG.info("VoiceBlocks WebSocket connected");
        }
        @Override public CompletionStage<?> onText(WebSocket ws, CharSequence data, boolean last) {
            try {
                text.append(data);
                if (text.length() > 16384) { text.setLength(0); ws.abort(); return null; }
                if (last) {
                    JsonObject m = JsonParser.parseString(text.toString()).getAsJsonObject();
                    text.setLength(0);
                    if (!id.equals(m.get("session").getAsString()) || m.get("version").getAsInt() != 1) return null;
                    String type = m.get("type").getAsString();
                    if ("control".equals(type)) {
                        runId = m.get("run_id").getAsString(); enabled = m.get("active").getAsBoolean();
                    } else if ("event".equals(type)) {
                        String eventId = m.get("event_id").getAsString();
                        String eventRun = m.get("run_id").getAsString();
                        String group = m.get("group_id").getAsString();
                        double expires = m.get("expires_at").getAsDouble();
                        long now = System.currentTimeMillis();
                        seen.entrySet().removeIf(e -> e.getValue() < now);
                        if (EventRules.valid(id, id, runId, eventRun, enabled, 1, eventId, expires, now)
                                && (groups.containsKey(group) || mobGroups.containsKey(group))
                                && !seen.containsKey(eventId)) {
                            seen.put(eventId, now + 60000);
                            if (seen.size() > 10000) seen.clear();
                            if (!incoming.offer(new Event(eventId, group, eventRun))) LOG.warn("VoiceBlocks queue full");
                        }
                    }
                }
            } catch (Exception e) { text.setLength(0); LOG.warn("Invalid bridge message ignored"); }
            finally { ws.request(1); }
            return null;
        }
        @Override public CompletionStage<?> onClose(WebSocket ws, int status, String reason) {
            if (socket == ws) { socket = null; enabled = false; text.setLength(0); }
            return null;
        }
        @Override public void onError(WebSocket ws, Throwable error) {
            if (socket == ws) { socket = null; enabled = false; text.setLength(0); }
        }
        synchronized void send(JsonObject data) {
            WebSocket target = socket;
            if (target == null || closed) return;
            String payload = GSON.toJson(data);
            outbound = outbound.handle((v, error) -> null).thenCompose(v -> target.sendText(payload, true));
        }
        void result(Batch batch) {
            JsonObject r = new JsonObject(); r.addProperty("type", "result"); r.addProperty("session", id);
            r.addProperty("event_id", batch.id); r.addProperty("removed", batch.removed);
            send(r);
            LOG.info("VoiceBlocks event completed: {} removed", batch.removed);
        }
        // Friendly mobs die on each mention; hostile mobs never die, they spawn near players.
        void mobEvent(MobKinds mobs, Batch batch) {
            Set<UUID> seen = new HashSet<>();
            for (ServerPlayer player : server.getPlayerList().getPlayers()) {
                ServerLevel level = player.level();
                BlockPos p = player.blockPosition();
                int r = config.radius;
                AABB area = new AABB(p.getX() - r, level.getMinY(), p.getZ() - r,
                        p.getX() + r + 1, level.getMaxY() + 1, p.getZ() + r + 1);
                for (Mob mob : level.getEntitiesOfClass(Mob.class, area,
                        m -> mobs.friendly().contains(m.getType()) && m.isAlive() && area.contains(m.position()))) {
                    if (seen.add(mob.getUUID())) {
                        mob.kill(level);
                        batch.removed++;
                    }
                }
                spawnNear(player, mobs.hostile());
            }
        }
        void spawnNear(ServerPlayer player, Set<EntityType<?>> types) {
            if (types.isEmpty()) return;
            ServerLevel level = player.level();
            EntityType<?>[] options = types.toArray(new EntityType<?>[0]);
            EntityType<?> type = options[level.getRandom().nextInt(options.length)];
            BlockPos center = player.blockPosition();
            for (int attempt = 0; attempt < 8; attempt++) {
                BlockPos pos = center.offset(level.getRandom().nextInt(21) - 10, 0, level.getRandom().nextInt(21) - 10);
                if (!level.getBlockState(pos).isSolidRender()
                        && type.spawn(level, pos, EntitySpawnReason.EVENT) != null) return;
            }
        }
        void tick() {
            if (closed) return;
            if (!enabled || !runId.equals(tickRunId)) {
                jobs.clear(); tickRunId = runId;
                if (!enabled) { incoming.clear(); return; }
            }
            while (jobs.size() < 256) {
                Event event = incoming.poll(); if (event == null) break;
                if (!runId.equals(event.run)) continue;
                Batch batch = new Batch(event.id);
                MobKinds mobs = mobGroups.get(event.group);
                if (mobs != null) {
                    mobEvent(mobs, batch);
                    result(batch);
                    continue;
                }
                for (ServerPlayer player : server.getPlayerList().getPlayers()) {
                    jobs.add(new Job(player, groups.get(event.group), batch)); batch.remaining++;
                }
                if (batch.remaining == 0) result(batch);
            }
            int checks = config.checksPerTick, changes = config.changesPerTick;
            while (checks > 0 && changes > 0 && !jobs.isEmpty() && enabled) {
                Job job = jobs.removeFirst();
                ServerPlayer player = server.getPlayerList().getPlayer(job.player);
                if (player != null && player.level() == job.level) {
                    // Share the tick across players and commands, one layer at a time.
                    int end = Math.min(job.area - job.index % job.area, checks) + job.index;
                    int y = layerY(job.firstY, job.level.getMinY(), job.level.getMaxY(), job.index / job.area);
                    while (job.index < end && changes > 0 && enabled) {
                        BlockPos pos = job.next(y);
                        checks--;
                        if (job.level.hasChunkAt(pos)
                                && job.targets.contains(job.level.getBlockState(pos).getBlock())
                                && job.level.setBlock(pos, Blocks.AIR.defaultBlockState(), 3)) {
                            changes--; job.batch.removed++;
                        }
                    }
                    if (job.index < job.total) {
                        jobs.addLast(job);
                        continue;
                    }
                }
                if (--job.batch.remaining == 0) result(job.batch);
            }
        }
        @Override public void close() {
            closed = true; enabled = false;
            WebSocket ws = socket; socket = null; if (ws != null) ws.abort();
            io.shutdownNow(); client.shutdownNow(); incoming.clear(); jobs.clear();
        }
    }
    record MobKinds(Set<EntityType<?>> friendly, Set<EntityType<?>> hostile) { }
    record Event(String id, String group, String run) { }
    static final class Batch { final String id; int remaining; long removed; Batch(String id) { this.id = id; } }
    // Alternate above and below the player's footing until one side runs out.
    static int layerY(int first, int min, int max, int layer) {
        int below = first - min, above = max - first;
        if (layer > 2 * Math.min(below, above))
            return below < above ? min + layer : max - layer;
        return first + ((layer & 1) == 0 ? -layer / 2 : (layer + 1) / 2);
    }
    final class Job {
        final UUID player; final Level level; final Set<Block> targets; final Batch batch;
        final int minX, minZ, width, area, firstY, total;
        int index;
        Job(ServerPlayer p, Set<Block> targets, Batch batch) {
            player = p.getUUID(); level = p.level(); this.targets = targets; this.batch = batch;
            BlockPos center = p.blockPosition();
            minX = center.getX() - config.radius; minZ = center.getZ() - config.radius;
            firstY = Math.clamp(center.getY() - 1, level.getMinY(), level.getMaxY());
            width = config.radius * 2 + 1;
            area = width * width;
            total = area * (level.getMaxY() - level.getMinY() + 1);
        }
        BlockPos next(int y) {
            int offset = index++ % area;
            return new BlockPos(minX + offset % width, y, minZ + offset / width);
        }
    }
}
