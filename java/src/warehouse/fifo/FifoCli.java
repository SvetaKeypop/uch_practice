package warehouse.fifo;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.Strictness;
import java.io.IOException;
import java.io.PrintWriter;
import java.io.Reader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

/** Reads the common fixture format and writes one JSON response per case. */
public final class FifoCli {
    private static final Gson JSON = new GsonBuilder().setStrictness(Strictness.STRICT).create();

    private FifoCli() {}

    public static void main(String[] args) throws IOException {
        if (args.length > 1) {
            throw new IllegalArgumentException("Usage: FifoCli [fixture.json]");
        }
        Path path = Path.of(args.length == 0 ? "fixtures/fifo-cases.json" : args[0]);
        FifoJson adapter = new FifoJson(new FifoStrategy());
        try (Reader reader = Files.newBufferedReader(path, StandardCharsets.UTF_8)) {
            JsonObject suite = JSON.fromJson(reader, JsonObject.class);
            PrintWriter output = new PrintWriter(System.out, true, StandardCharsets.UTF_8);
            for (JsonElement entry : suite.getAsJsonArray("cases")) {
                JsonObject testCase = entry.getAsJsonObject();
                JsonObject input = testCase.getAsJsonObject("input");
                PickResult result = adapter.evaluate(input.get("stock"), input.get("request"));
                JsonObject response = new JsonObject();
                response.add("case_id", testCase.get("case_id"));
                response.add("result", FifoJson.encode(result));
                output.println(JSON.toJson(response));
            }
        }
    }
}
