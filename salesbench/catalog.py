"""Versioned structural and semantic catalog shared by all configurations."""
from .data import RULES, SCHEMA
from .olist import LINKS, TABLES, TYPES

VERSION = "catalog-v1"
FIXTURE_TABLES = frozenset({"orders", "customers", "items", "returns"})
GRAINS = {
    "customers": "Одна запись customer_id на заказ.",
    "orders": "Заказ, ключ order_id.",
    "order_items": "Позиция заказа, ключ (order_id, order_item_id).",
    "order_payments": "Запись оплаты, ключ (order_id, payment_sequential).",
    "order_reviews": "Строка отзыва, review_id и order_id могут повторяться.",
    "products": "Товар, ключ product_id.",
    "sellers": "Продавец, ключ seller_id.",
    "geolocation": "Наблюдение координат, префикс индекса не уникален.",
    "product_category_name_translation": "Перевод категории, ключ product_category_name.",
}
METRICS = {
    "revenue": "Выручка в BRL = SUM(order_items.price) только для delivered, без freight_value.",
    "payments": "Сумма оплат в BRL = SUM(order_payments.payment_value). Статус применять только при явно заданном фильтре.",
    "freight": "Оплата доставки в BRL = SUM(order_items.freight_value). Базовый срез delivered.",
    "customers": "Уникальные покупатели = COUNT(DISTINCT customer_unique_id), соединение заказов по customer_id.",
    "cancellations": "Отмена = order_status = 'canceled'. Доля отмен = отмененные / все заказы в срезе. unavailable отдельно.",
    "late": "Просрочка = DATE(order_delivered_customer_date) > DATE(order_estimated_delivery_date) для delivered с обеими датами. Доля = просроченные / такие delivered.",
    "delivery_time": "Время доставки в днях = разница между фактической доставкой покупателю и покупкой. Считать delivered с обеими датами.",
    "aov": "Средний чек = средняя товарная выручка по delivered заказам с позициями. Сначала сумма price по order_id.",
    "returns": "Датасет не содержит фактов возврата товара, refund или возврата денег.",
    "time": "Месяц заказа по order_purchase_timestamp, формат YYYY-MM. Исходные timestamps без часового пояса.",
    "unsupported": "При недостаточных данных сообщи ограничение. Для неоднозначного выбора метрики задай один уточняющий вопрос.",
}
JOIN_WARNING = (
    "Позиции, оплаты и отзывы могут иметь несколько строк на заказ. "
    "Перед соединением агрегируй каждую дочернюю таблицу до нужного зерна. "
    "Не используй SUM(DISTINCT сумма) для устранения размножения. "
    "Координаты по префиксу ZIP требуют отдельной дедупликации."
)


def allowed_tables(dataset):
    return frozenset(TABLES) if dataset == "olist" else FIXTURE_TABLES


def get_schema(dataset):
    if dataset == "fixture":
        return SCHEMA
    if dataset != "olist":
        raise ValueError("Unknown dataset")
    return {name: dict(columns=dict(zip(spec[0].split(), map(TYPES.__getitem__, spec[1]))), key=spec[2].split(), grain=GRAINS[name])
            for name, spec in TABLES.items()}


def get_metric_definition(dataset):
    if dataset == "fixture":
        return RULES
    if dataset != "olist":
        raise ValueError("Unknown dataset")
    return METRICS


def get_join_paths(dataset):
    if dataset == "fixture":
        return {"paths": "orders.customer_id → customers.id, items.order_id → orders.id, returns.order_id → orders.id",
                "warning": "Агрегируй возвраты до уровня заказа."}
    if dataset != "olist":
        raise ValueError("Unknown dataset")
    return {"paths": [f"{c}.{f} → {p}.{t}" for c, f, p, t in LINKS], "warning": JOIN_WARNING}
