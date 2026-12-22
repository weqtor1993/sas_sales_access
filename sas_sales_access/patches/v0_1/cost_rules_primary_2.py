"""TZ-07 R-47: формула витрат для Первинки-2 (та сама, що для Первинки-1, за рішенням власника). Ідемпотентно."""

from sas_sales_access.patches.v0_1 import seed_cost_rules


def execute():
	seed_cost_rules.execute()
