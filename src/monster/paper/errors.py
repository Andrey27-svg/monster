class PaperExchangeError(Exception):
    """Base error for deterministic paper execution."""


class PaperValidationError(PaperExchangeError):
    pass


class InsufficientBalanceError(PaperValidationError):
    pass


class PositionNotFoundError(PaperValidationError):
    pass


class StaleMarketPriceError(PaperValidationError):
    pass


class AnalyticalPipelineUnavailableError(PaperValidationError):
    pass


class StaleOrderBookError(PaperValidationError):
    pass
