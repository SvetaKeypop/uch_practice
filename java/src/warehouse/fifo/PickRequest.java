package warehouse.fifo;

public record PickRequest(int depositorId, int contractId, String sku, int quantityUnits) {}
