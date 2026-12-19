package warehouse.fifo;

import java.time.Instant;

public record StockRow(
    int depositorId,
    int contractId,
    String sku,
    int lotId,
    int cellId,
    Instant receivedAt,
    int quantityUnits
) {}
