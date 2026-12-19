package warehouse.fifo;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;

public final class FifoStrategy implements PickingStrategy {
    private static final Comparator<StockRow> RECEIPT_ORDER = Comparator
        .comparing(StockRow::receivedAt)
        .thenComparingInt(StockRow::lotId)
        .thenComparingInt(StockRow::cellId);

    @Override
    public PickResult plan(List<StockRow> stock, PickRequest request) {
        List<StockRow> candidates = new ArrayList<>();
        long availableUnits = 0;
        for (StockRow row : stock) {
            if (row.depositorId() == request.depositorId()
                && row.contractId() == request.contractId()
                && row.sku().equals(request.sku())) {
                candidates.add(row);
                availableUnits += row.quantityUnits();
            }
        }

        int requestedUnits = request.quantityUnits();
        if (availableUnits < requestedUnits) {
            return new PickResult.Shortage(availableUnits, requestedUnits - availableUnits);
        }
        return new PickResult.Success(buildPickLines(candidates, requestedUnits));
    }

    private static List<PickLine> buildPickLines(List<StockRow> candidates, int remainingUnits) {
        candidates.sort(RECEIPT_ORDER);
        List<PickLine> lines = new ArrayList<>();
        for (StockRow row : candidates) {
            int pickedUnits = Math.min(remainingUnits, row.quantityUnits());
            lines.add(new PickLine(row.lotId(), row.cellId(), pickedUnits));
            remainingUnits -= pickedUnits;
            if (remainingUnits == 0) {
                break;
            }
        }
        return lines;
    }
}
