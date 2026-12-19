package warehouse.fifo;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.regex.Pattern;
import warehouse.fifo.PickResult.InputError;
import warehouse.fifo.PickResult.InvalidInput;

/** Validates the shared JSON contract and adapts it to a typed picking strategy. */
final class FifoJson {
    private static final Set<String> REQUEST_FIELDS = Set.of(
        "depositor_id", "contract_id", "sku", "quantity_units", "selection_mode"
    );
    private static final Set<String> STOCK_FIELDS = Set.of(
        "depositor_id", "contract_id", "sku", "lot_id", "cell_id", "received_at", "quantity_units"
    );
    private static final Pattern RECEIPT_TIMESTAMP = Pattern.compile(
        "[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"
    );

    private final PickingStrategy strategy;

    FifoJson(PickingStrategy strategy) {
        this.strategy = strategy;
    }

    PickResult evaluate(JsonElement stock, JsonElement request) {
        if (!(request instanceof JsonObject fields) || !REQUEST_FIELDS.containsAll(fields.keySet())) {
            return new InvalidInput(InputError.INVALID_REQUEST);
        }
        int depositorId = positiveInt(fields.get("depositor_id"));
        int contractId = positiveInt(fields.get("contract_id"));
        String sku = nonemptyString(fields.get("sku"));
        String mode = fields.has("selection_mode")
            ? nonemptyString(fields.get("selection_mode")) : "fifo";
        if (depositorId == 0 || contractId == 0 || sku == null || mode == null) {
            return new InvalidInput(InputError.INVALID_REQUEST);
        }
        int quantityUnits = positiveInt(fields.get("quantity_units"));
        if (quantityUnits == 0) {
            return new InvalidInput(InputError.INVALID_QUANTITY);
        }
        if (!mode.equals("fifo")) {
            return new InvalidInput(InputError.UNSUPPORTED_MODE);
        }
        if (!(stock instanceof JsonArray array)) {
            return new InvalidInput(InputError.INVALID_SNAPSHOT);
        }

        List<StockRow> rows = new ArrayList<>(array.size());
        for (JsonElement element : array) {
            StockRow row = parseStockRow(element);
            if (row == null) {
                return new InvalidInput(InputError.INVALID_SNAPSHOT);
            }
            rows.add(row);
        }
        return strategy.plan(rows, new PickRequest(depositorId, contractId, sku, quantityUnits));
    }

    private static StockRow parseStockRow(JsonElement element) {
        if (!(element instanceof JsonObject row) || !row.keySet().equals(STOCK_FIELDS)) {
            return null;
        }
        int depositorId = positiveInt(row.get("depositor_id"));
        int contractId = positiveInt(row.get("contract_id"));
        String sku = nonemptyString(row.get("sku"));
        int lotId = positiveInt(row.get("lot_id"));
        int cellId = positiveInt(row.get("cell_id"));
        Instant receivedAt = receiptTime(row.get("received_at"));
        int quantityUnits = positiveInt(row.get("quantity_units"));
        if (depositorId == 0 || contractId == 0 || sku == null || lotId == 0 || cellId == 0
            || receivedAt == null || quantityUnits == 0) {
            return null;
        }
        return new StockRow(depositorId, contractId, sku, lotId, cellId, receivedAt, quantityUnits);
    }

    private static int positiveInt(JsonElement element) {
        if (element == null || !element.isJsonPrimitive() || !element.getAsJsonPrimitive().isNumber()) {
            return 0;
        }
        try {
            // Parsing the JSON number text rejects decimal and exponent forms.
            return Math.max(0, Integer.parseInt(element.getAsString()));
        } catch (NumberFormatException exception) {
            return 0;
        }
    }

    private static String nonemptyString(JsonElement element) {
        if (element == null || !element.isJsonPrimitive() || !element.getAsJsonPrimitive().isString()) {
            return null;
        }
        String value = element.getAsString();
        return value.isEmpty() ? null : value;
    }

    private static Instant receiptTime(JsonElement element) {
        String value = nonemptyString(element);
        if (value == null || value.startsWith("0000") || !RECEIPT_TIMESTAMP.matcher(value).matches()) {
            return null;
        }
        try {
            return OffsetDateTime.parse(value).toInstant();
        } catch (DateTimeParseException exception) {
            return null;
        }
    }

    static JsonObject encode(PickResult result) {
        JsonObject json = new JsonObject();
        switch (result) {
            case PickResult.Success success -> {
                json.addProperty("status", "ok");
                JsonArray lines = new JsonArray();
                for (PickLine line : success.lines()) {
                    JsonObject item = new JsonObject();
                    item.addProperty("lot_id", line.lotId());
                    item.addProperty("cell_id", line.cellId());
                    item.addProperty("quantity_units", line.quantityUnits());
                    lines.add(item);
                }
                json.add("lines", lines);
            }
            case PickResult.Shortage shortage -> {
                json.addProperty("status", "insufficient_stock");
                json.addProperty("available_units", shortage.availableUnits());
                json.addProperty("missing_units", shortage.missingUnits());
            }
            case InvalidInput invalid -> json.addProperty("status", invalid.error().status());
        }
        return json;
    }
}
