package warehouse.fifo;

import java.util.List;

public abstract sealed class PickResult
    permits PickResult.Success, PickResult.Shortage, PickResult.InvalidInput {

    public static final class Success extends PickResult {
        private final List<PickLine> lines;

        public Success(List<PickLine> lines) {
            this.lines = List.copyOf(lines);
        }

        public List<PickLine> lines() {
            return lines;
        }
    }

    public static final class Shortage extends PickResult {
        private final long availableUnits;
        private final long missingUnits;

        public Shortage(long availableUnits, long missingUnits) {
            this.availableUnits = availableUnits;
            this.missingUnits = missingUnits;
        }

        public long availableUnits() {
            return availableUnits;
        }

        public long missingUnits() {
            return missingUnits;
        }
    }

    public static final class InvalidInput extends PickResult {
        private final InputError error;

        public InvalidInput(InputError error) {
            this.error = error;
        }

        public InputError error() {
            return error;
        }
    }

    public enum InputError {
        INVALID_REQUEST("invalid_request"),
        INVALID_QUANTITY("invalid_quantity"),
        UNSUPPORTED_MODE("unsupported_mode"),
        INVALID_SNAPSHOT("invalid_snapshot");

        private final String status;

        InputError(String status) {
            this.status = status;
        }

        public String status() {
            return status;
        }
    }
}
