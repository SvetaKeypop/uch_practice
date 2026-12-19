package warehouse.fifo;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonObject;
import com.google.gson.Strictness;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.PrintWriter;
import java.io.Reader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;

/** Measures the same strategy used by FifoCli after its adapter prepares the input. */
public final class FifoBenchmark {
    private static final Gson JSON = new GsonBuilder().setStrictness(Strictness.STRICT).create();
    private static volatile PickResult lastResult;

    private record Input(List<StockRow> stock, PickRequest request) {}

    private FifoBenchmark() {}

    public static void main(String[] args) throws Exception {
        Path path = Path.of(args[0]);
        int batch = Integer.parseInt(args[1]);
        int warmupBatches = Integer.parseInt(args[2]);
        int sampleCount = Integer.parseInt(args[3]);
        PrintWriter output = new PrintWriter(System.out, true, StandardCharsets.UTF_8);
        BufferedReader parent = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        PickingStrategy strategy = new FifoStrategy();

        marker(output, parent, Map.of("phase", "runtime_ready", "pid", ProcessHandle.current().pid()));
        long started = System.nanoTime();
        Input input = prepare(path);
        marker(output, parent, Map.of("phase", "input_ready", "prepare_ns", System.nanoTime() - started));

        for (int i = 0; i < warmupBatches; i++) {
            runBatch(strategy, input, batch);
        }
        long[] durations = new long[sampleCount];
        for (int i = 0; i < sampleCount; i++) {
            started = System.nanoTime();
            runBatch(strategy, input, batch);
            durations[i] = System.nanoTime() - started;
        }
        marker(output, parent, Map.of("phase", "selection_done", "sample_batch_ns", durations));

        if (!(lastResult instanceof PickResult.Success success)) {
            throw new IllegalStateException("Expected a successful benchmark result");
        }
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        for (PickLine line : success.lines()) {
            String record = line.lotId() + "," + line.cellId() + "," + line.quantityUnits() + "\n";
            digest.update(record.getBytes(StandardCharsets.US_ASCII));
        }
        output.println(JSON.toJson(Map.of("phase", "result", "lines", success.lines().size(),
                                         "sha256", HexFormat.of().formatHex(digest.digest()))));
    }

    private static void runBatch(PickingStrategy strategy, Input input, int batch) {
        for (int call = 0; call < batch; call++) {
            // Keep results observable even when measuring repeated calls on the same input.
            lastResult = strategy.plan(input.stock(), input.request());
        }
    }

    private static Input prepare(Path path) throws Exception {
        Input[] captured = new Input[1];
        FifoJson adapter = new FifoJson((stock, request) -> {
            captured[0] = new Input(stock, request);
            return new PickResult.Success(List.of());
        });
        try (Reader reader = Files.newBufferedReader(path, StandardCharsets.UTF_8)) {
            JsonObject json = JSON.fromJson(reader, JsonObject.class);
            if (adapter.evaluate(json.get("stock"), json.get("request")) instanceof PickResult.InvalidInput) {
                throw new IllegalArgumentException("Invalid benchmark input");
            }
        }
        return captured[0];
    }

    private static void marker(PrintWriter output, BufferedReader parent, Map<String, ?> data) throws Exception {
        output.println(JSON.toJson(data));
        if (parent.readLine() == null) {
            throw new IllegalStateException("Benchmark driver disconnected");
        }
    }
}
