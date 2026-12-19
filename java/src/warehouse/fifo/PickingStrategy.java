package warehouse.fifo;

import java.util.List;

/** Plans a pick from validated data without changing the snapshot. */
public interface PickingStrategy {
    PickResult plan(List<StockRow> stock, PickRequest request);
}
