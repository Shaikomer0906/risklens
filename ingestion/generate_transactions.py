"""
RiskLens - Synthetic Transaction Generator

Generates a pool of fake accounts, each with a "normal spending profile,"
then generates transactions against those accounts. Most transactions fit
the account's profile. A small percentage are deliberately seeded as
fraud patterns (amount anomaly, location jump, velocity spike) so the
downstream ML model has real signal to learn from.
"""

import random
import uuid
from datetime import datetime, timedelta

import pandas as pd
from faker import Faker

fake = Faker()
Faker.seed(42)      # reproducible fake data
random.seed(42)      # reproducible fraud injection

NUM_ACCOUNTS = 500
NUM_TRANSACTIONS = 20000
FRAUD_RATE = 0.04     # ~4% of transactions will be fraudulent
DAYS_OF_HISTORY = 90

MERCHANT_CATEGORIES = [
    "Grocery", "Electronics", "Restaurant", "Gas Station",
    "Online Retail", "Travel", "Pharmacy", "Entertainment"
]


def generate_accounts(n):
    """
    Create a pool of fake accounts. Each account gets a 'normal spending
    profile': a typical transaction amount range and a home city. This is
    the baseline that fraud will later deviate from.
    """
    accounts = []
    for _ in range(n):
        account_id = str(uuid.uuid4())[:8]
        home_city = fake.city()
        home_state = fake.state_abbr()

        # Most people have modest typical spend; a few have higher limits.
        # This mirrors real-world income/spending variance.
        typical_min = round(random.uniform(5, 40), 2)
        typical_max = round(typical_min + random.uniform(30, 150), 2)

        accounts.append({
            "account_id": account_id,
            "customer_name": fake.name(),
            "home_city": home_city,
            "home_state": home_state,
            "typical_min_amount": typical_min,
            "typical_max_amount": typical_max,
        })
    return pd.DataFrame(accounts)


def random_timestamp():
    """Random timestamp within the last DAYS_OF_HISTORY days."""
    start = datetime.now() - timedelta(days=DAYS_OF_HISTORY)
    random_seconds = random.randint(0, DAYS_OF_HISTORY * 24 * 60 * 60)
    return start + timedelta(seconds=random_seconds)


def generate_normal_transaction(account):
    """
    A transaction that fits the account's normal profile:
    amount within their typical range, merchant in their home city.
    """
    amount = round(random.uniform(
        account["typical_min_amount"],
        account["typical_max_amount"]
    ), 2)

    return {
        "transaction_id": str(uuid.uuid4()),
        "account_id": account["account_id"],
        "timestamp": random_timestamp(),
        "amount": amount,
        "merchant": fake.company(),
        "merchant_category": random.choice(MERCHANT_CATEGORIES),
        "city": account["home_city"],
        "state": account["home_state"],
        "is_fraud": 0,
        "fraud_type": None,
    }


def generate_fraud_transaction(account):
    """
    A transaction that deliberately breaks the account's normal profile.
    Randomly picks one of three fraud signatures.
    """
    fraud_type = random.choice(["amount_anomaly", "location_jump", "velocity_spike"])
    txn = generate_normal_transaction(account)
    txn["is_fraud"] = 1
    txn["fraud_type"] = fraud_type

    if fraud_type == "amount_anomaly":
        # Spend far above what this account normally does
        txn["amount"] = round(account["typical_max_amount"] * random.uniform(5, 15), 2)

    elif fraud_type == "location_jump":
        # Transaction happens in a city nowhere near home - "impossible travel"
        txn["city"] = fake.city()
        txn["state"] = fake.state_abbr()

    elif fraud_type == "velocity_spike":
        # Timestamp clustered tightly with other transactions (handled at
        # the batch level below - here we just mark a short time window)
        txn["timestamp"] = random_timestamp()

    return txn


def generate_velocity_cluster(account, base_txn):
    """
    Generates 3-6 rapid-fire transactions within a few minutes of each
    other on the same account - a classic card-testing fraud pattern.
    """
    cluster = []
    base_time = base_txn["timestamp"]
    count = random.randint(3, 6)
    for i in range(count):
        txn = generate_normal_transaction(account)
        txn["timestamp"] = base_time + timedelta(minutes=random.randint(1, 5) * i)
        txn["amount"] = round(random.uniform(1, 15), 2)  # small test charges
        txn["is_fraud"] = 1
        txn["fraud_type"] = "velocity_spike"
        cluster.append(txn)
    return cluster


def generate_transactions(accounts_df, n):
    transactions = []
    accounts = accounts_df.to_dict("records")
    num_fraud = int(n * FRAUD_RATE)
    num_normal = n - num_fraud

    for _ in range(num_normal):
        account = random.choice(accounts)
        transactions.append(generate_normal_transaction(account))

    fraud_generated = 0
    while fraud_generated < num_fraud:
        account = random.choice(accounts)
        fraud_type = random.choice(["amount_anomaly", "location_jump", "velocity_spike"])

        if fraud_type == "velocity_spike":
            base_txn = generate_normal_transaction(account)
            cluster = generate_velocity_cluster(account, base_txn)
            transactions.extend(cluster)
            fraud_generated += len(cluster)
        else:
            txn = generate_fraud_transaction(account)
            transactions.append(txn)
            fraud_generated += 1

    df = pd.DataFrame(transactions)
    df = df.sort_values("timestamp").reset_index(drop=True)
    return df


if __name__ == "__main__":
    print(f"Generating {NUM_ACCOUNTS} accounts...")
    accounts_df = generate_accounts(NUM_ACCOUNTS)

    print(f"Generating ~{NUM_TRANSACTIONS} transactions (~{FRAUD_RATE*100:.0f}% fraud)...")
    transactions_df = generate_transactions(accounts_df, NUM_TRANSACTIONS)

    accounts_df.to_csv("accounts.csv", index=False)
    transactions_df.to_csv("transactions.csv", index=False)

    print(f"\nDone.")
    print(f"Accounts: {len(accounts_df)}")
    print(f"Transactions: {len(transactions_df)}")
    print(f"Fraud transactions: {transactions_df['is_fraud'].sum()} "
          f"({transactions_df['is_fraud'].mean()*100:.2f}%)")
    print(f"\nFraud type breakdown:")
    print(transactions_df[transactions_df['is_fraud'] == 1]['fraud_type'].value_counts())
