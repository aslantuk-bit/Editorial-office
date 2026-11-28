"""Transport outcomes shared by direct publishers and archived adapters."""
TELEGRAM_FORMAT_ERROR = 'Telegram не принял оформление текста. Уберите оформление в версии и одобрите заново.'
class DeliveryUnknown(ValueError):
 """A write may have reached the provider. Never retry without reconciliation."""
class DeliveryRejected(ValueError):
 """No write was attempted, or provider explicitly rejected it."""
class DeliveryNotPublished(DeliveryRejected):
 """Provider definitively failed processing, or no final publish could have been called."""
