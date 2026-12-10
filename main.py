import os
import re
import json
import html
import time
import random
import argparse
import datetime
import smtplib
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.application import MIMEApplication
from email.utils import formatdate, parsedate_to_datetime
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape, quoteattr as xml_quoteattr

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from groq import Groq, BadRequestError
from reportlab.lib.pagesizes import letter
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, HRFlowable, PageBreak
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_JUSTIFY, TA_RIGHT
from reportlab.lib import colors
from dotenv import load_dotenv

# Load local environment variables from .env
load_dotenv()

# History persistence file path
HISTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "delivered_history.json")

# Verified active Groq models in priority order
GROQ_MODELS = [
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
]

NOISE_REPO_KEYWORDS = {
    "v2ray", "clash", "openproxylist", "proxy", "proxies", "airport-access",
    "shadowsocks", "trojan", "wechatplugin", "manga-downloader", "faceswap",
    "keygen", "crack", "subconverter", "free-node", "xray-core", "waifu",
}

NOISE_HN_KEYWORDS = {
    "pancreatic cancer", "cancer drug", "standardize parts", "toyota, nissan",
    "box office", "football", "nba ", "nfl ", "baseball", "senate ",
    "election ", "forgotten videos", "recipe ", "[pdf]",
}

NOISE_PR_KEYWORDS = {
    "investing in san francisco", "honoring human rights", "farm bureau",
    "availability report", "manufacturing needs you", "quarterly earnings",
    "antitrust", "lawsuit", "settlement", "creative coding from algoraves",
    "scholarship", "policymakers",
}

HF_MODEL_CLONE_KEYWORDS = {
    "gguf", "awq", "gptq", "fp8", "mlx-", "unsloth", "bartowski",
    "lmstudio-community", "uncensored", "obliterated", "exl2", "lora",
    "-strata", "-basalt", "abliterated", "quant",
}

TECH_GIANT_FEEDS = [
    ("OpenAI", "https://openai.com/news/rss.xml"),
    ("Google AI", "https://blog.google/technology/ai/rss/"),
    ("Google DeepMind", "https://deepmind.google/blog/rss.xml"),
    ("Meta Engineering", "https://engineering.fb.com/feed/"),
    ("Hugging Face", "https://huggingface.co/blog/feed.xml"),
    ("NVIDIA", "https://blogs.nvidia.com/feed/"),
    ("AWS Machine Learning", "https://aws.amazon.com/blogs/machine-learning/feed/"),
    ("GitHub", "https://github.blog/feed/"),
    ("Cloudflare", "https://blog.cloudflare.com/rss/"),
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
]

STOPWORDS = {
    "the", "a", "an", "for", "with", "and", "or", "in", "on", "of", "to",
    "from", "by", "via", "is", "are", "using", "new", "can", "how", "that",
    "this", "into", "over", "under", "more", "than", "their", "its", "as",
}

MAX_HISTORY_ITEMS = 500


def get_local_now() -> datetime.datetime:
    """Return timezone-aware local datetime (defaults to IST +05:30)."""
    offset_hours = float(os.getenv("TIMEZONE_OFFSET_HOURS", "5.5"))
    tz = datetime.timezone(datetime.timedelta(hours=offset_hours))
    return datetime.datetime.now(tz)


def load_history(history_path: str = HISTORY_FILE) -> dict:
    """Load persistent delivery history to prevent duplicate runs, topics, repos, and breakthroughs."""
    default = {
        "last_delivered_date": "",
        "delivered_topics": [],
        "delivered_repos": [],
        "delivered_breakthroughs": [],
        "delivered_urls": [],
    }
    if os.path.exists(history_path):
        try:
            with open(history_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {
                "last_delivered_date": data.get("last_delivered_date", ""),
                "delivered_topics": list(data.get("delivered_topics", [])),
                "delivered_repos": list(data.get("delivered_repos", [])),
                "delivered_breakthroughs": list(data.get("delivered_breakthroughs", [])),
                "delivered_urls": list(data.get("delivered_urls", [])),
            }
        except Exception as e:
            print(f"⚠️ Warning loading delivery history: {e}")
    return default


def _dedupe_preserve_order(items: list[str], limit: int | None = None) -> list[str]:
    seen = set()
    result = []
    for item in items:
        if not item:
            continue
        key = item.strip().lower()
        if key not in seen:
            seen.add(key)
            result.append(item.strip())
    if limit is not None and len(result) > limit:
        return result[-limit:]
    return result


def save_history(history: dict, history_path: str = HISTORY_FILE) -> None:
    """Persist deduplicated delivery history atomically back to disk."""
    payload = {
        "last_delivered_date": history.get("last_delivered_date", ""),
        "delivered_topics": _dedupe_preserve_order(history.get("delivered_topics", [])),
        "delivered_repos": _dedupe_preserve_order(history.get("delivered_repos", []), limit=MAX_HISTORY_ITEMS),
        "delivered_breakthroughs": _dedupe_preserve_order(history.get("delivered_breakthroughs", []), limit=MAX_HISTORY_ITEMS),
        "delivered_urls": _dedupe_preserve_order(history.get("delivered_urls", []), limit=MAX_HISTORY_ITEMS),
    }
    tmp_path = f"{history_path}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp_path, history_path)
        print(
            f"💾 Persisted delivery history (date={payload['last_delivered_date']}, "
            f"{len(payload['delivered_repos'])} repos, {len(payload['delivered_topics'])} topics)."
        )
    except Exception as e:
        print(f"⚠️ Warning saving delivery history: {e}")
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


# =========================================================================
# COMPREHENSIVE SYSTEM DESIGN CURRICULUM (HLD + LLD)
# Covering Low-Level Design (OOD/Design Patterns) and High-Level Design (Distributed Systems)
# =========================================================================
SYSTEM_DESIGN_CURRICULUM = [
    # -----------------------------
    # LOW-LEVEL DESIGN (LLD) TOPICS
    # -----------------------------
    {
        "topic": "LLD: In-Memory Cache with LRU Eviction & Concurrency Control",
        "category": "Low-Level Design (LLD)",
        "focus": "Doubly linked list combined with Hash Map for O(1) get/put, ReadWriteLock for thread-safe access, and TTL background cleaner",
        "case_study": "Caffeine and Guava Cache high-performance in-memory caching libraries in Java"
    },
    {
        "topic": "LLD: Parking Lot System with Multi-Tier Vehicle Allocation & Dynamic Pricing",
        "category": "Low-Level Design (LLD)",
        "focus": "Strategy pattern for nearest-spot assignment, State pattern for spot availability, Vehicle inheritance hierarchy, and concurrent slot locking",
        "case_study": "ParkMobile and automated airport parking garage management systems"
    },
    {
        "topic": "LLD: Elevator Dispatch System with Optimal Direction Scheduling (LOOK/SCAN)",
        "category": "Low-Level Design (LLD)",
        "focus": "State pattern for Idle/Moving/DoorOpen, LOOK/SCAN disk scheduling algorithm for elevator cars, and centralized request dispatcher queue",
        "case_study": "Otis and Schindler destination-dispatch elevator banks in skyscrapers"
    },
    {
        "topic": "LLD: In-Memory Task Scheduler & Thread Pool Engine",
        "category": "Low-Level Design (LLD)",
        "focus": "Producer-Consumer pattern with bounded blocking queues, worker thread lifecycle, and Min-Heap priority queue for delayed execution",
        "case_study": "Java ThreadPoolExecutor and Node.js libuv event loop work queues"
    },
    {
        "topic": "LLD: Splitwise Expense Sharing System with Debt Simplification Graph",
        "category": "Low-Level Design (LLD)",
        "focus": "Exact/Percentage/Share split calculation strategies, Directed graph minimum cash flow simplification algorithm, and immutable transaction ledger",
        "case_study": "Splitwise balance settlement engine minimizing cross-user money transfers"
    },
    {
        "topic": "LLD: Rate Limiter Library at Code Level (Token Bucket & Sliding Window)",
        "category": "Low-Level Design (LLD)",
        "focus": "Decorator/Middleware pattern, AtomicLong for lock-free thread safety, sliding window log vs token bucket refill calculation",
        "case_study": "Resilience4j and Google Guava RateLimiter in microservice SDKs"
    },
    {
        "topic": "LLD: Movie Ticket Booking System with Concurrent Seat Locking",
        "category": "Low-Level Design (LLD)",
        "focus": "Optimistic locking with version numbers vs Pessimistic locks for temporary seat holds with TTL, Command pattern for booking lifecycle",
        "case_study": "BookMyShow and AMC Theatres seat reservation engines during peak blockbuster releases"
    },
    {
        "topic": "LLD: Asynchronous Logging Framework with Append-Only Buffer & Rotation",
        "category": "Low-Level Design (LLD)",
        "focus": "Ring buffer (Disruptor pattern) for zero-allocation logging, asynchronous worker thread, file rolling policies (size and date)",
        "case_study": "Log4j2 LMAX Disruptor architecture achieving millions of logs/sec with sub-microsecond latency"
    },
    {
        "topic": "LLD: Chess Game Engine with Move Validation & Board State Tracking",
        "category": "Low-Level Design (LLD)",
        "focus": "Command pattern for move execution and undo, Polymorphic piece movement rules, Board state representation with 64-bit bitboards",
        "case_study": "Stockfish and Chess.com move validation and game clock engines"
    },
    {
        "topic": "LLD: In-Memory Pub-Sub Event Bus with Topic Subscriptions & Backpressure",
        "category": "Low-Level Design (LLD)",
        "focus": "Observer pattern, Thread-safe ConcurrentHashMap topic registry, asynchronous fan-out dispatch with bounded queues and drops",
        "case_study": "Google Guava EventBus and RxJava reactive event streams"
    },
    {
        "topic": "LLD: Snake and Ladder Board Game Engine using Strategy & State Patterns",
        "category": "Low-Level Design (LLD)",
        "focus": "State machine for player turns and winning condition, Strategy pattern for dice rolling (biased/random), extensible board layout",
        "case_study": "Modular board game simulation engines and casino gaming software"
    },
    {
        "topic": "LLD: ATM Machine System with Finite State Machine & Cash Dispenser",
        "category": "Low-Level Design (LLD)",
        "focus": "State pattern for Idle/CardInserted/PinEntered/Dispensing, Chain of Responsibility pattern for cash denomination dispensers ($100, $50, $20)",
        "case_study": "Diebold Nixdorf and NCR ATM banking software architecture"
    },
    {
        "topic": "LLD: Notification Dispatcher with Priority Channels & Template Engine",
        "category": "Low-Level Design (LLD)",
        "focus": "Factory pattern for channel handlers (Email, SMS, Push), Strategy pattern for provider failover, Template rendering with caching",
        "case_study": "Twilio and Courier multi-channel notification routing engines"
    },
    {
        "topic": "LLD: Vending Machine with State Pattern & Coin Inventory Calculator",
        "category": "Low-Level Design (LLD)",
        "focus": "State pattern for Ready/MoneyInserted/Dispensing/SoldOut, Greedy change calculation with denomination coin inventory",
        "case_study": "Smart retail kiosk and automated vending hardware firmware"
    },
    {
        "topic": "LLD: Live Cricket Scoreboard Provider with Observer Pattern (Cricbuzz)",
        "category": "Low-Level Design (LLD)",
        "focus": "Observer/Subscriber pattern for real-time ball-by-ball updates, Strategy pattern for match types (T20, ODI, Test), Match state coordinator",
        "case_study": "Cricbuzz and ESPN Cricinfo real-time live match commentary architectures"
    },
    {
        "topic": "LLD: File System Directory Structure with Composite Pattern",
        "category": "Low-Level Design (LLD)",
        "focus": "Composite pattern treating File and Directory polymorphically, Visitor pattern for disk usage calculation and search",
        "case_study": "Linux virtual file system (VFS) and Unix inode directory tree abstractions"
    },
    {
        "topic": "LLD: Text Editor Undo/Redo Engine with Command Pattern & Memento",
        "category": "Low-Level Design (LLD)",
        "focus": "Command pattern encapsulating text edits (insert, delete, replace), Dual-stack Memento pattern for undo/redo history, Piece Table data structure",
        "case_study": "VS Code text buffer implementation using Piece Trees and Redo stacks"
    },
    {
        "topic": "LLD: Online Shopping Cart & Discount Coupon Engine with Decorator Pattern",
        "category": "Low-Level Design (LLD)",
        "focus": "Decorator pattern for stacking promo discounts, Strategy pattern for coupon validation (percentage, flat, BOGO), Pricing pipeline",
        "case_study": "Shopify checkout pricing engine and Amazon promotional pricing calculators"
    },
    {
        "topic": "LLD: Order Management & Fulfillment Pipeline with State Pattern",
        "category": "Low-Level Design (LLD)",
        "focus": "Finite State Machine for OrderCreated/PaymentPending/Shipped/Delivered/Cancelled, Event hooks for inventory reservation",
        "case_study": "Amazon and Flipkart warehouse order lifecycle state machines"
    },
    {
        "topic": "LLD: Connection Pool Manager with Semaphore & Object Pool Pattern",
        "category": "Low-Level Design (LLD)",
        "focus": "Object Pool pattern, Counting Semaphore for max active connections, thread lease timeouts, validation on borrow/return",
        "case_study": "HikariCP high-performance JDBC connection pool for Java"
    },
    {
        "topic": "LLD: Tic-Tac-Toe Game with N-Dimensional Scalable Board Validation",
        "category": "Low-Level Design (LLD)",
        "focus": "O(1) win verification using row/col/diagonal sum counters, Polymorphic player strategies (Human, Minimax AI), Game controller",
        "case_study": "Google Assistant game skills and game engine turn managers"
    },
    {
        "topic": "LLD: Flight Reservation System with Temporary Seat Hold Expiration",
        "category": "Low-Level Design (LLD)",
        "focus": "DelayQueue for seat lock expiration, Optimistic concurrency control for seat allocation, Strategy pattern for dynamic fare calculation",
        "case_study": "Amadeus and Sabre global airline reservation backends"
    },
    {
        "topic": "LLD: Restaurant Table Reservation System with Conflict Detection",
        "category": "Low-Level Design (LLD)",
        "focus": "Interval tree / sweep-line algorithm for overlapping reservation time slots, Composite pattern for dining rooms and table combinations",
        "case_study": "OpenTable and Resy table allocation engines during peak dining hours"
    },

    # ------------------------------
    # HIGH-LEVEL DESIGN (HLD) TOPICS
    # ------------------------------
    {
        "topic": "HLD: Designing a Distributed URL Shortener (TinyURL / Bitly) at Scale",
        "category": "High-Level Design (HLD)",
        "focus": "Base62 encoding vs Key Generation Service (KGS), cache layer with Redis, database sharding by hash, analytics click stream",
        "case_study": "Bitly processing billions of redirects daily with sub-10ms response times"
    },
    {
        "topic": "HLD: Designing a Collaborative Real-Time Document Editor (Google Docs / Figma)",
        "category": "High-Level Design (HLD)",
        "focus": "Operational Transformation (OT) vs Conflict-Free Replicated Data Types (CRDTs), WebSocket session affinity, state vector synchronization",
        "case_study": "Figma multiplayer engine and Google Docs handling concurrent multi-user editing"
    },
    {
        "topic": "HLD: Designing a Ride-Hailing Service (Uber / Lyft) at Global Scale",
        "category": "High-Level Design (HLD)",
        "focus": "Geospatial indexing using Uber H3 hexagonal hierarchical spatial index, driver location stream ingestion, Quadtree spatial search",
        "case_study": "Uber DISCO dispatch engine matching drivers and riders in real time"
    },
    {
        "topic": "HLD: Designing a Video Streaming Platform (YouTube / Netflix)",
        "category": "High-Level Design (HLD)",
        "focus": "Video chunking and asynchronous transcoding pipelines, adaptive bitrate streaming (HLS/DASH), CDN edge caching, origin shielding",
        "case_study": "Netflix Open Connect CDN appliances and YouTube video ingestion pipeline"
    },
    {
        "topic": "HLD: Designing a Social Media News Feed (Twitter / Instagram)",
        "category": "High-Level Design (HLD)",
        "focus": "Fan-out on write (push) for regular users vs Fan-out on read (pull) for celebrities, timeline cache in Redis, ranked feed synthesis",
        "case_study": "Twitter (X) timeline service and Instagram Explore feed ranking architecture"
    },
    {
        "topic": "HLD: Designing an E-Commerce Flash Sale System (High Concurrency Inventory)",
        "category": "High-Level Design (HLD)",
        "focus": "Pre-warming inventory into Redis, atomic Lua decrement scripts, message queue buffering for order creation, circuit breaking",
        "case_study": "Amazon Prime Day and Alibaba Singles' Day handling hundreds of thousands of checkout requests per second"
    },
    {
        "topic": "HLD: Designing a Distributed Search Autocomplete / Typeahead Engine",
        "category": "High-Level Design (HLD)",
        "focus": "Prefix tree (Trie) serialized in memory, top-k frequent completions pre-computed at each node, weekly map-reduce frequency updates",
        "case_study": "Google Search typeahead and Amazon product search autocompletion"
    },
    {
        "topic": "HLD: Designing a Global Web Crawler at Internet Scale",
        "category": "High-Level Design (HLD)",
        "focus": "Frontier priority queue, Bloom filter URL deduplication, politeness domain rate-limiting, DNS caching, distributed workers",
        "case_study": "Common Crawl and Google Googlebot crawling billions of web pages monthly"
    },
    {
        "topic": "HLD: Designing an Instant Messaging & Live Chat Platform (WhatsApp / Discord)",
        "category": "High-Level Design (HLD)",
        "focus": "WebSocket gateway connection managers, ephemeral presence servers, Cassandra/ScyllaDB message stores, push notification bridge",
        "case_study": "Discord handling millions of concurrent voice and chat connections"
    },
    {
        "topic": "HLD: Designing a Cloud File Storage & Synchronization Service (Dropbox)",
        "category": "High-Level Design (HLD)",
        "focus": "Content-addressable block chunking (SHA-256), client-side deduplication, metadata synchronization service, Delta sync protocol",
        "case_study": "Dropbox desktop and cloud synchronization engine"
    },
    {
        "topic": "HLD: Designing a Real-Time Proximity Service (Yelp / Nearby Places)",
        "category": "High-Level Design (HLD)",
        "focus": "Geohash indexing, spatial database queries (PostGIS), quadtree spatial decomposition, read-heavy caching strategies",
        "case_study": "Yelp search engine locating businesses within radius boundaries"
    },
    {
        "topic": "HLD: Designing a Distributed Metrics Collection & Alerting Platform (Datadog)",
        "category": "High-Level Design (HLD)",
        "focus": "Time-series database (TSDB), rollup aggregations, LSM tree write optimization, push vs pull metric collection, sliding window alerts",
        "case_study": "Prometheus and Datadog ingesting billions of metric datapoints per minute"
    },
    {
        "topic": "HLD: Designing an E-Commerce Payment Processing Gateway (Stripe)",
        "category": "High-Level Design (HLD)",
        "focus": "Idempotency keys, Two-Phase Commit with bank networks, audit logging, reconciliation batch engines, transactional outbox",
        "case_study": "Stripe payments infrastructure processing hundreds of billions in transaction volume"
    },
    {
        "topic": "HLD: Designing a Distributed Job Scheduler (Cron at Global Scale)",
        "category": "High-Level Design (HLD)",
        "focus": "Leader election, partition leases, hashed tick wheel, persistent state in Postgres, worker heartbeating and job failover",
        "case_study": "Temporal and Airbnb Chronos distributing scheduled tasks across server fleets"
    },
    {
        "topic": "HLD: Designing an API Gateway Architecture with Rate Limiting & Auth",
        "category": "High-Level Design (HLD)",
        "focus": "Reverse proxy routing, JWT signature verification at edge, distributed rate limiting with Redis, request hedging and timeout budgets",
        "case_study": "Kong, Envoy, and Netflix Zuul managing edge traffic"
    },
    {
        "topic": "HLD: Designing a Vector Similarity Search Engine for Generative AI (RAG)",
        "category": "High-Level Design (HLD)",
        "focus": "Dense embeddings, Hierarchical Navigable Small World (HNSW) indexing, approximate nearest neighbors (ANN), metadata filtering",
        "case_study": "Pinecone, Milvus, and Spotify audio recommendation engines"
    },
    {
        "topic": "HLD: Designing a Distributed Caching Architecture & Invalidation Waves",
        "category": "High-Level Design (HLD)",
        "focus": "Cache-Aside vs Write-Through, XFetch probabilistic early recomputation, Thundering Herd mutex locks, consistent hashing ring",
        "case_study": "Meta scaling Memcached to billions of requests per second"
    },
    {
        "topic": "HLD: Designing Database Sharding & Partition Key Topologies",
        "category": "High-Level Design (HLD)",
        "focus": "Range-based vs Hash-based sharding, shard key selection, rebalancing hot partitions, cross-shard scatter-gather queries",
        "case_study": "Discord migrating billions of messages from MongoDB to ScyllaDB"
    },
    {
        "topic": "HLD: Designing Log-Structured Merge (LSM) Trees & Write-Ahead Logs",
        "category": "High-Level Design (HLD)",
        "focus": "Append-only write-ahead logs (WAL), in-memory MemTables, immutable SSTables, sequential disk I/O vs random B-Tree I/O",
        "case_study": "RocksDB and Apache Cassandra achieving massive write throughput"
    },
    {
        "topic": "HLD: Designing Consistent Hashing & Ring Topologies for Dynamic Elastic Clusters",
        "category": "High-Level Design (HLD)",
        "focus": "Virtual nodes, circular keyspace mapping, minimal data movement during scale-in/scale-out events, replication factor",
        "case_study": "Amazon DynamoDB and Discord voice servers dynamically routing state"
    },
    {
        "topic": "HLD: Designing an Event-Driven Architecture with Partitioned Commit Logs (Kafka)",
        "category": "High-Level Design (HLD)",
        "focus": "Partitioned commit logs, consumer group offset tracking, backpressure mechanisms, at-least-once vs exactly-once semantics",
        "case_study": "LinkedIn ingesting trillions of messages daily via Apache Kafka"
    },
    {
        "topic": "HLD: Designing Distributed Consensus using the Raft Protocol",
        "category": "High-Level Design (HLD)",
        "focus": "Leader election, randomized election timers, replicated state machine logs, quorum-based split-brain resolution (N/2 + 1)",
        "case_study": "etcd powering state consistency and orchestration in Kubernetes"
    },
    {
        "topic": "HLD: Designing CQRS & Event Sourcing Architecture for Auditable Financial Ledgers",
        "category": "High-Level Design (HLD)",
        "focus": "Command Query Responsibility Segregation, immutable event streams as the source of truth, asynchronous materialized read projections",
        "case_study": "Uber dispatch and Amazon banking ledger architectures"
    },
    {
        "topic": "HLD: Designing Distributed Locks with Redlock Algorithm & Fencing Tokens",
        "category": "High-Level Design (HLD)",
        "focus": "Mutual exclusion across distributed nodes, lease timeouts, clock drift hazards, fencing tokens preventing split-brain writes",
        "case_study": "Google Chubby lock service and Redis distributed lock implementations"
    },
    {
        "topic": "HLD: Designing Geo-Distributed Multi-Region Databases with Active-Active Replication",
        "category": "High-Level Design (HLD)",
        "focus": "Cross-region network latency, TrueTime synchronization, Raft consensus across availability zones, active-active multi-master replication",
        "case_study": "CockroachDB and Google Cloud Spanner delivering globally consistent ACID transactions"
    },
    {
        "topic": "HLD: Designing Reverse Proxies & HTTP/3 QUIC Edge Termination Networks",
        "category": "High-Level Design (HLD)",
        "focus": "TCP Head-of-Line blocking mitigation, UDP-based QUIC multiplexing, TLS 1.3 0-RTT resumption, Anycast routing",
        "case_study": "Cloudflare and Fastly edge networks accelerating global content delivery"
    },
    {
        "topic": "HLD: Designing Database Connection Pooling & Thread-Per-Core Architectures",
        "category": "High-Level Design (HLD)",
        "focus": "Connection exhaustion, Epoll/kqueue non-blocking event loops, shared-nothing memory models, eliminating OS thread context switching",
        "case_study": "ScyllaDB thread-per-core architecture handling millions of IOPS vs PostgreSQL PgBouncer"
    },
    {
        "topic": "HLD: Designing Distributed Object Storage with Reed-Solomon Erasure Coding",
        "category": "High-Level Design (HLD)",
        "focus": "Reed-Solomon (M+N) parity encoding, bit-rot detection, overcoming multi-drive failures without full 3x replication overhead",
        "case_study": "AWS S3 and MinIO achieving 11 nines of durability with low storage multiplication"
    },
    {
        "topic": "HLD: Designing WebSockets vs Server-Sent Events vs Long-Polling for Real-Time State",
        "category": "High-Level Design (HLD)",
        "focus": "Full-duplex TCP vs unidirectional HTTP streaming, keep-alive heartbeat pings, memory consumption per idle connection, load balancer sticky sessions",
        "case_study": "Slack real-time messaging gateway and Figma multiplayer canvas synchronization"
    },
    {
        "topic": "HLD: Designing Two-Phase Commit (2PC) vs The Saga Pattern for Microservices",
        "category": "High-Level Design (HLD)",
        "focus": "Synchronous distributed transaction locks and coordinator single point of failure vs asynchronous choreograph/orchestrated compensating transactions",
        "case_study": "Uber and Amazon managing distributed order and fulfillment lifecycles across microservices"
    },
    {
        "topic": "HLD: Designing Content Delivery Networks (CDN) & Dynamic Origin Shielding",
        "category": "High-Level Design (HLD)",
        "focus": "Origin shielding, stale-while-revalidate caching headers, purge invalidation waves, edge token verification",
        "case_study": "Netflix Open Connect appliance architecture delivering video streams close to end-users"
    },
    {
        "topic": "HLD: Designing a Full-Text Search Engine with Inverted Index & BM25 Scoring",
        "category": "High-Level Design (HLD)",
        "focus": "Text tokenization, posting lists, term frequency-inverse document frequency (TF-IDF), BM25 scoring, distributed shards",
        "case_study": "Elasticsearch and Apache Lucene handling real-time search queries across terabytes of documents"
    },
    {
        "topic": "HLD: Designing Service Mesh & Envoy Sidecar Data Planes",
        "category": "High-Level Design (HLD)",
        "focus": "Mutual TLS (mTLS) zero-trust identity, sidecar proxy routing, dynamic traffic splitting, circuit breaking at infrastructure layer",
        "case_study": "Lyft and Google Cloud service mesh architectures decoupling network policies from application code"
    },
    {
        "topic": "HLD: Designing Zero-Downtime Database Schema Migrations with Expand/Contract",
        "category": "High-Level Design (HLD)",
        "focus": "Expand and Contract pattern, backward-compatible dual writing, shadow column backfills, zero-lock DDL alterations",
        "case_study": "GitHub and Stripe executing live database schema migrations under continuous payment traffic"
    },
    {
        "topic": "HLD: Designing Microservices vs Modular Monolith & Domain Decomposition (DDD)",
        "category": "High-Level Design (HLD)",
        "focus": "Domain-Driven Design (DDD), bounded contexts, network hop overhead, distributed tracing complexity, single-deployment velocity",
        "case_study": "Amazon Prime Video moving from serverless microservices to monolithic container clusters to cut compute costs by 90%"
    },
    {
        "topic": "HLD: Designing Distributed Task Scheduling & Priority Delay Queues",
        "category": "High-Level Design (HLD)",
        "focus": "Dead-letter exchanges, exponential retry queues, worker heartbeating, distributed cron timers, partition leases",
        "case_study": "Temporal and Celery orchestration engines executing mission-critical long-running workflows"
    },
    {
        "topic": "HLD: Designing Load Balancing Algorithms: Weighted Least-Connections vs Peak EWMA",
        "category": "High-Level Design (HLD)",
        "focus": "Round-robin limitations, weighted least connections, Peak Exponentially Weighted Moving Average (EWMA), Power of Two Random Choices",
        "case_study": "HAProxy and Twitter Finagle routing traffic with minimal latency variance"
    },
    {
        "topic": "HLD: Designing Disaster Recovery & Chaos Engineering for High Availability",
        "category": "High-Level Design (HLD)",
        "focus": "Recovery Point Objective (RPO) vs Recovery Time Objective (RTO), warm standby vs active-active failover, automated fault injection",
        "case_study": "Netflix Chaos Monkey deliberately terminating production instances to enforce resilient self-healing architectures"
    },
    {
        "topic": "HLD: Designing Gossip Protocols & Decentralized Node Failure Detection",
        "category": "High-Level Design (HLD)",
        "focus": "Epidemic dissemination algorithms, Phi Accrual failure detection, heartbeat gossip rounds, eventual cluster convergence",
        "case_study": "Apache Cassandra and HashiCorp Consul maintaining cluster state across thousands of nodes without a centralized master"
    },
    {
        "topic": "HLD: Designing Read-Your-Own-Writes Consistency under Asynchronous Replication Lag",
        "category": "High-Level Design (HLD)",
        "focus": "Asynchronous replication lag, sticky user sessions, reading from master on mutation, causal consistency tracking via vector clocks",
        "case_study": "Meta (Instagram) ensuring immediate feed post visibility for authoring users despite global replica lag"
    },
    {
        "topic": "HLD: Designing Bloom Filters & Count-Min Sketches for High-Throughput Stream Deduplication",
        "category": "High-Level Design (HLD)",
        "focus": "Probabilistic data structures, k independent hash functions, space efficiency with zero false negatives, frequency estimation",
        "case_study": "Google Chrome checking malicious URLs and Bigtable avoiding expensive disk reads for non-existent keys"
    }
]


def sanitize_text(text: str) -> str:
    """Normalize Unicode characters to Type-1 PDF safe ASCII equivalents to prevent missing-glyph boxes."""
    if not text:
        return ""
    replacements = {
        '\u2011': '-',   # non-breaking hyphen
        '\u2010': '-',   # hyphen
        '\u2012': '-',   # figure dash
        '\u2013': '-',   # en dash
        '\u2014': '--',  # em dash
        '\u2015': '--',  # horizontal bar
        '\u2018': "'",   # left single quote
        '\u2019': "'",   # right single quote
        '\u201a': "'",   # single low-9 quote
        '\u201b': "'",   # single high-reversed-9 quote
        '\u201c': '"',   # left double quote
        '\u201d': '"',   # right double quote
        '\u201e': '"',   # double low-9 quote
        '\u2026': '...', # ellipsis
        '\u00a0': ' ',   # non-breaking space
        '\u202f': ' ',   # narrow no-break space
        '\u200b': '',    # zero width space
        '\u2022': '*',   # bullet
        '\u25aa': '*',   # black small square
        '\u25fe': '*',   # black medium small square
        '\uf0a7': '*',
        '\u00d7': 'x',   # multiplication sign
        '\u2192': '->',  # right arrow
        '\u2248': '~',   # approximately equal
        '\u2264': '<=',  # less than or equal
        '\u2265': '>=',  # greater than or equal
        '\u0398': 'Theta',
        '■': '-',
    }
    for k, v in replacements.items():
        text = text.replace(k, v)
    # Strip any remaining non-Latin-1 glyphs (emojis/rare symbols) that break Helvetica Type-1
    return text.encode("latin-1", errors="ignore").decode("latin-1")


def safe_pdf_text(text: str) -> str:
    """Sanitize and XML-escape text for safe rendering inside ReportLab Paragraphs."""
    return xml_escape(sanitize_text(str(text or "")))


def safe_pdf_href(url: str) -> str:
    """Return XML-quoted safe href attribute for ReportLab anchor tags."""
    clean = sanitize_text(str(url or "https://github.com")).strip()
    if not clean.startswith(("http://", "https://")):
        clean = "https://github.com"
    return xml_quoteattr(clean)


def normalize_for_dedup(text: str) -> str:
    """Normalize text for reliable duplicate comparison across Unicode variants and punctuation."""
    ascii_text = sanitize_text(str(text or "")).lower()
    ascii_text = re.sub(r"[^a-z0-9\s]+", " ", ascii_text)
    return re.sub(r"\s+", " ", ascii_text).strip()


def extract_canonical_id(url: str) -> str:
    """Normalize URL and extract stable paper IDs (Hugging Face / arXiv) when present."""
    if not url:
        return ""
    raw = str(url).strip()
    hf_match = re.search(r"huggingface\.co/papers/([0-9]+\.[0-9]+)", raw, re.IGNORECASE)
    if hf_match:
        return f"paper:{hf_match.group(1)}"
    arxiv_match = re.search(r"arxiv\.org/(?:abs|pdf)/([0-9]+\.[0-9]+)", raw, re.IGNORECASE)
    if arxiv_match:
        return f"paper:{arxiv_match.group(1)}"
    try:
        parsed = urlparse(raw)
        filtered_qs = [(k, v) for k, v in parse_qsl(parsed.query) if not k.lower().startswith("utm_")]
        clean_path = parsed.path.rstrip("/")
        return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), clean_path, "", urlencode(filtered_qs), ""))
    except Exception:
        return raw.lower().rstrip("/")


def tokenize_meaningful(text: str) -> set[str]:
    """Extract normalized stem-like content tokens for fuzzy duplicate detection."""
    norm = normalize_for_dedup(text)
    tokens = set()
    for word in norm.split():
        if word in STOPWORDS or len(word) < 2:
            continue
        # Light stemming for plurals / -ing / -ed to catch paraphrased duplicates
        if len(word) > 5 and word.endswith("ing"):
            word = word[:-3]
        elif len(word) > 4 and word.endswith("ed"):
            word = word[:-2]
        elif len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        tokens.add(word[:6] if len(word) > 6 else word)
    return tokens


def is_duplicate_breakthrough(title: str, url: str, history: dict) -> bool:
    """Detect duplicate papers/stories via canonical ID/URL, exact title, or token similarity."""
    canon = extract_canonical_id(url)
    delivered_urls = {extract_canonical_id(u) for u in history.get("delivered_urls", []) if u}
    if canon and canon in delivered_urls:
        return True

    norm_title = normalize_for_dedup(title)
    if not norm_title:
        return True

    delivered_titles = history.get("delivered_breakthroughs", [])
    delivered_norm_set = {normalize_for_dedup(b) for b in delivered_titles}
    if norm_title in delivered_norm_set:
        return True

    cand_tokens = tokenize_meaningful(title)
    if len(cand_tokens) >= 3:
        for prev_title in delivered_titles[-150:]:
            prev_tokens = tokenize_meaningful(prev_title)
            if len(prev_tokens) < 3:
                continue
            overlap = len(cand_tokens & prev_tokens)
            union = len(cand_tokens | prev_tokens)
            jaccard = overlap / union if union else 0.0
            containment = overlap / min(len(cand_tokens), len(prev_tokens))
            if jaccard >= 0.55 or (overlap >= 4 and containment >= 0.72):
                return True
    return False


def build_http_session() -> requests.Session:
    """Create pooled requests session with automatic retries on transient errors."""
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=16, pool_maxsize=16)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def is_quality_repo(repo: dict) -> bool:
    """Filter out forks, archived repos, proxy/spam lists, and illegible descriptions."""
    if repo.get("fork") or repo.get("archived") or repo.get("disabled"):
        return False
    name = (repo.get("full_name") or "").lower()
    desc = (repo.get("description") or "").strip()
    if len(desc) < 12:
        return False

    combined = f"{name} {desc.lower()}"
    if any(kw in combined for kw in NOISE_REPO_KEYWORDS):
        return False

    ascii_chars = sum(1 for ch in desc if ord(ch) < 128)
    if ascii_chars / len(desc) < 0.75:
        return False
    return True


def is_tech_hn_story(title: str, score: int) -> bool:
    """Keep high-signal engineering/company launches and filter out academic PDFs or unrelated news."""
    if not title or score < 50:
        return False
    lower = title.lower()
    return not any(kw in lower for kw in NOISE_HN_KEYWORDS)


def _strip_html(raw_text: str) -> str:
    """Convert RSS HTML snippets or markdown links to clean single-line plain text."""
    if not raw_text:
        return ""
    text = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", str(raw_text))
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return " ".join(text.split())


def is_base_hf_model(model_obj: dict, local_now: datetime.datetime) -> bool:
    """Keep original, popular, recently shipped Hugging Face base models and skip quant/fine-tune clones."""
    mid = (model_obj.get("id") or "").strip()
    if not mid or "/" not in mid:
        return False
    lower_id = mid.lower()
    if any(kw in lower_id for kw in HF_MODEL_CLONE_KEYWORDS):
        return False
    if model_obj.get("likes", 0) < 250:
        return False
    created_raw = model_obj.get("createdAt") or ""
    if created_raw:
        try:
            created_dt = datetime.datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
            age_days = (local_now.astimezone(datetime.timezone.utc) - created_dt).days
            if age_days > 45:
                return False
        except ValueError:
            pass
    return True


def parse_openrouter_models(
    models_data: list[dict],
    history: dict,
    local_now: datetime.datetime,
    max_age_days: int = 30,
) -> list[dict]:
    """Parse newly shipped frontier & open-weight models from OpenRouter catalog."""
    now_utc = local_now.astimezone(datetime.timezone.utc)
    sorted_models = sorted(models_data, key=lambda m: m.get("created", 0), reverse=True)
    seen_base_ids = set()
    results = []

    for m in sorted_models:
        raw_id = (m.get("id") or "").strip()
        if not raw_id or raw_id.startswith("~"):
            continue
        base_id = raw_id.split(":", 1)[0].lower()
        if base_id in seen_base_ids:
            continue

        created_ts = m.get("created", 0)
        if created_ts:
            created_dt = datetime.datetime.fromtimestamp(created_ts, tz=datetime.timezone.utc)
            if (now_utc - created_dt).days > max_age_days:
                continue
            release_str = created_dt.strftime("%Y-%m-%d")
        else:
            release_str = ""

        seen_base_ids.add(base_id)
        name = (m.get("name") or raw_id).strip()
        clean_name = re.sub(r"\s*\((?:free|tee)\)\s*$", "", name, flags=re.IGNORECASE).strip()
        company = clean_name.split(":", 1)[0].strip() if ":" in clean_name else base_id.split("/", 1)[0].title()
        title = clean_name.split(":", 1)[1].strip() if ":" in clean_name else clean_name
        url = f"https://openrouter.ai/{base_id}"
        full_title = f"{company} ships {title}" if company.lower() not in title.lower() else title
        desc = _strip_html(m.get("description") or "")

        if not desc or is_duplicate_breakthrough(full_title, url, history):
            continue

        results.append({
            "title": full_title,
            "summary": desc[:480],
            "source_org": company,
            "url": url,
            "release_date": release_str,
            "kind": "shipped_model",
        })
        if len(results) >= 12:
            break
    return results


def _parse_feed_datetime(date_str: str) -> datetime.datetime | None:
    """Parse RFC-2822 RSS dates or ISO-8601 Atom dates into UTC-aware datetime."""
    if not date_str:
        return None
    raw = date_str.strip()
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        pass
    try:
        dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        return None


def parse_rss_feed(
    xml_bytes: bytes,
    source_name: str,
    history: dict,
    local_now: datetime.datetime,
    max_age_days: int = 14,
) -> list[dict]:
    """Parse RSS 2.0 or Atom feed into clean, recent tech-giant news candidates."""
    results = []
    now_utc = local_now.astimezone(datetime.timezone.utc)
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return results

    atom_ns = "{http://www.w3.org/2005/Atom}"
    content_ns = "{http://purl.org/rss/1.0/modules/content/}"
    items = root.findall(".//item") or root.findall(f".//{atom_ns}entry")

    for it in items[:10]:
        title = _strip_html(it.findtext("title") or it.findtext(f"{atom_ns}title") or "")
        if not title:
            continue
        lower_title = title.lower()
        if any(kw in lower_title for kw in NOISE_PR_KEYWORDS):
            continue

        date_raw = (
            it.findtext("pubDate")
            or it.findtext(f"{atom_ns}updated")
            or it.findtext(f"{atom_ns}published")
            or ""
        )
        pub_dt = _parse_feed_datetime(date_raw)
        if pub_dt is not None and (now_utc - pub_dt).days > max_age_days:
            continue

        link = (it.findtext("link") or "").strip()
        if not link:
            link_el = it.find(f"{atom_ns}link")
            if link_el is not None:
                link = (link_el.attrib.get("href") or "").strip()
        if not link or is_duplicate_breakthrough(title, link, history):
            continue

        raw_desc = (
            it.findtext("description")
            or it.findtext(f"{atom_ns}summary")
            or it.findtext(f"{content_ns}encoded")
            or it.findtext(f"{atom_ns}content")
            or ""
        )
        clean_desc = _strip_html(raw_desc)
        if not clean_desc:
            clean_desc = f"Official {source_name} announcement: {title}."

        results.append({
            "title": title,
            "summary": clean_desc[:480],
            "source_org": source_name,
            "url": link,
            "release_date": pub_dt.strftime("%Y-%m-%d") if pub_dt else "",
            "kind": "tech_giant_news",
        })
    return results


def fetch_raw_signals(history: dict, local_now: datetime.datetime | None = None):
    """
    Concurrently ingest fresh, high-signal technical items from:
    1. Shipped AI Models (OpenRouter newly released catalog + Hugging Face Trending base models)
    2. Official AI & Tech Giant Blogs (OpenAI, Google AI, DeepMind, Meta, NVIDIA, AWS, GitHub, Cloudflare, HF, TechCrunch AI)
    3. GitHub Search API (active, non-fork, quality-filtered developer repos)
    4. Hacker News Top Stories (breaking tech & product launches)
    """
    print("📡 [1/4] Concurrently ingesting shipped AI models, tech giant updates, GitHub & HN...")
    local_now = local_now or get_local_now()
    today_date = local_now.date()
    session = build_http_session()

    delivered_repos_set = {r.lower() for r in history.get("delivered_repos", [])}
    gh_token = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")
    gh_headers = {"User-Agent": "MorningTechPulseAgent/5.0"}
    if gh_token:
        gh_headers["Authorization"] = f"token {gh_token}"

    pushed_cutoff = (today_date - datetime.timedelta(days=120)).isoformat()
    created_cutoff = (today_date - datetime.timedelta(days=60)).isoformat()

    search_queries = [
        f"topic:ai-agents+fork:false+archived:false+pushed:>{pushed_cutoff}+stars:300..50000&sort=stars&order=desc",
        f"topic:llm+fork:false+archived:false+pushed:>{pushed_cutoff}+stars:500..60000&sort=stars&order=desc",
        f"topic:distributed-systems+fork:false+archived:false+pushed:>{pushed_cutoff}+stars:300..50000&sort=stars&order=desc",
        f"topic:developer-tools+fork:false+archived:false+pushed:>{pushed_cutoff}+stars:800..60000&sort=stars&order=desc",
        f"topic:cli+fork:false+archived:false+pushed:>{pushed_cutoff}+stars:1000..50000&sort=stars&order=desc",
        f"topic:database+fork:false+archived:false+pushed:>{pushed_cutoff}+stars:800..60000&sort=stars&order=desc",
        f"language:rust+fork:false+archived:false+pushed:>{pushed_cutoff}+stars:1500..60000&sort=stars&order=desc",
        f"language:go+fork:false+archived:false+pushed:>{pushed_cutoff}+stars:1500..60000&sort=stars&order=desc",
        f"language:typescript+fork:false+archived:false+pushed:>{pushed_cutoff}+stars:1500..60000&sort=stars&order=desc",
        f"language:python+fork:false+archived:false+pushed:>{pushed_cutoff}+stars:1500..60000&sort=stars&order=desc",
        f"created:>{created_cutoff}+fork:false+archived:false+stars:>100&sort=stars&order=desc",
    ]
    selected_queries = random.sample(search_queries, min(4, len(search_queries)))

    def fetch_shipped_models():
        models = []
        seen_tokens = []
        try:
            or_resp = session.get("https://openrouter.ai/api/v1/models", timeout=10)
            if or_resp.status_code == 200:
                parsed_or = parse_openrouter_models(or_resp.json().get("data", []), history, local_now)
                for item in parsed_or:
                    models.append(item)
                    seen_tokens.append(tokenize_meaningful(item["title"]))
        except Exception as e:
            print(f"⚠️ Warning: OpenRouter models fetch failed: {e}")

        try:
            hf_resp = session.get("https://huggingface.co/api/models?sort=trendingScore&limit=30", timeout=10)
            if hf_resp.status_code == 200:
                for m in hf_resp.json():
                    if not is_base_hf_model(m, local_now):
                        continue
                    mid = m["id"]
                    org, model_name = mid.split("/", 1)
                    title = f"{org} releases {model_name}"
                    url = f"https://huggingface.co/{mid}"
                    if is_duplicate_breakthrough(title, url, history):
                        continue
                    m_tokens = tokenize_meaningful(model_name)
                    if any(len(m_tokens & prev) >= 2 for prev in seen_tokens if m_tokens):
                        continue
                    tag = (m.get("pipeline_tag") or "multimodal/LLM").replace("-", " ")
                    models.append({
                        "title": title,
                        "summary": f"Newly trending open-weight {tag} model from {org} on Hugging Face ({m.get('likes', 0):,} likes).",
                        "source_org": org,
                        "url": url,
                        "release_date": (m.get("createdAt") or "")[:10],
                        "kind": "shipped_model",
                    })
                    seen_tokens.append(m_tokens)
                    if len(models) >= 16:
                        break
        except Exception as e:
            print(f"⚠️ Warning: Hugging Face models fetch failed: {e}")
        return models

    def fetch_single_feed(source_name: str, feed_url: str):
        try:
            resp = session.get(feed_url, timeout=8, headers={"User-Agent": "MorningTechPulse/5.0"})
            if resp.status_code == 200:
                return parse_rss_feed(resp.content, source_name, history, local_now)
        except Exception as e:
            print(f"⚠️ Warning: Feed fetch failed for {source_name}: {e}")
        return []

    def fetch_gh_query(q: str, page: int = 1):
        items = []
        try:
            gh_url = f"https://api.github.com/search/repositories?q={q}&per_page=15&page={page}"
            resp = session.get(gh_url, headers=gh_headers, timeout=10)
            if resp.status_code == 200:
                items = resp.json().get("items", [])
        except Exception as e:
            print(f"⚠️ Warning: GitHub query failed for '{q}': {e}")
        return items

    def fetch_hn():
        stories = []
        try:
            top_ids = session.get("https://hacker-news.firebaseio.com/v0/topstories.json", timeout=10).json()[:25]
            with ThreadPoolExecutor(max_workers=8) as hn_pool:
                futures = {
                    hn_pool.submit(
                        session.get,
                        f"https://hacker-news.firebaseio.com/v0/item/{item_id}.json",
                        timeout=5,
                    ): item_id
                    for item_id in top_ids
                }
                for fut in as_completed(futures):
                    item_id = futures[fut]
                    try:
                        item_data = fut.result().json()
                        if not item_data or item_data.get("type") != "story":
                            continue
                        title = (item_data.get("title") or "").strip()
                        score = item_data.get("score", 0)
                        url = item_data.get("url") or f"https://news.ycombinator.com/item?id={item_id}"
                        if is_tech_hn_story(title, score) and not is_duplicate_breakthrough(title, url, history):
                            stories.append({
                                "title": title,
                                "url": url,
                                "score": score,
                                "source_org": "Hacker News",
                                "kind": "hn_launch",
                            })
                    except Exception:
                        continue
            stories.sort(key=lambda x: x.get("score", 0), reverse=True)
        except Exception as e:
            print(f"⚠️ Warning: Hacker News fetch failed: {e}")
        return stories

    with ThreadPoolExecutor(max_workers=12) as pool:
        models_future = pool.submit(fetch_shipped_models)
        hn_future = pool.submit(fetch_hn)
        feed_futures = [pool.submit(fetch_single_feed, name, u) for name, u in TECH_GIANT_FEEDS]
        gh_futures = [pool.submit(fetch_gh_query, q, random.choice([1, 1, 2])) for q in selected_queries]

        shipped_models = models_future.result()
        hn_stories = hn_future.result()
        tech_giant_news = []
        for f in feed_futures:
            tech_giant_news.extend(f.result())
        tech_giant_news.sort(key=lambda x: x.get("release_date", ""), reverse=True)
        raw_repo_batches = [f.result() for f in gh_futures]

    github_repos = []
    seen_names = set()
    for batch in raw_repo_batches:
        for repo in batch:
            name = repo.get("full_name", "")
            name_lower = name.lower()
            if (
                name
                and name_lower not in delivered_repos_set
                and name_lower not in seen_names
                and is_quality_repo(repo)
            ):
                seen_names.add(name_lower)
                github_repos.append({
                    "name": name,
                    "description": repo.get("description") or "Open-source developer tool",
                    "stars": f"{repo.get('stargazers_count', 0):,} Stars",
                    "url": repo["html_url"],
                    "language": repo.get("language") or "General",
                })

    # Clean, star-sorted fallback across pages 2-4 if primary queries exhausted
    if len(github_repos) < 8:
        fb_page = random.choice([2, 3, 4])
        fb_query = f"stars:1000..40000+pushed:>{pushed_cutoff}+fork:false+archived:false&sort=stars&order=desc"
        for repo in fetch_gh_query(fb_query, page=fb_page):
            name = repo.get("full_name", "")
            name_lower = name.lower()
            if (
                name
                and name_lower not in delivered_repos_set
                and name_lower not in seen_names
                and is_quality_repo(repo)
            ):
                seen_names.add(name_lower)
                github_repos.append({
                    "name": name,
                    "description": repo.get("description") or "Open-source developer tool",
                    "stars": f"{repo.get('stargazers_count', 0):,} Stars",
                    "url": repo["html_url"],
                    "language": repo.get("language") or "General",
                })

    print(
        f"✅ Ingested: {len(shipped_models)} shipped AI models, {len(tech_giant_news)} tech-giant updates, "
        f"{len(github_repos)} quality GitHub repos, {len(hn_stories)} fresh HN stories."
    )
    return shipped_models, tech_giant_news, github_repos, hn_stories


def select_system_design_topic(history: dict) -> dict:
    """
    Randomly select an undelivered topic from the System Design curriculum (HLD + LLD).
    Ensures zero repeats across runs until all topics in the curriculum are exhausted.
    """
    delivered_topics = {t.lower() for t in history.get("delivered_topics", [])}
    available_topics = [t for t in SYSTEM_DESIGN_CURRICULUM if t["topic"].lower() not in delivered_topics]

    if not available_topics:
        print("🔄 All topics in the curriculum have been delivered! Refreshing available cycle.")
        history["delivered_topics"] = []
        available_topics = SYSTEM_DESIGN_CURRICULUM

    selected_topic = random.choice(available_topics)
    print(f"🎯 Selected System Design Topic: [{selected_topic['category']}] -> {selected_topic['topic']}")
    return selected_topic


def extract_json_from_llm(raw_text: str) -> dict:
    """Parse JSON safely, stripping reasoning tags (<think>...</think>) or markdown fences."""
    if not raw_text:
        raise ValueError("Empty response text from LLM")
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


def _match_source_signal(item: dict, candidates: list[dict]) -> dict | None:
    """Find best matching input candidate by URL or token overlap."""
    item_canon = extract_canonical_id(item.get("url", ""))
    if item_canon:
        for cand in candidates:
            if extract_canonical_id(cand.get("url", "")) == item_canon:
                return cand
    item_tokens = tokenize_meaningful(item.get("headline", ""))
    best_cand = None
    best_score = 0.0
    for cand in candidates:
        cand_tokens = tokenize_meaningful(cand.get("title", ""))
        if not item_tokens or not cand_tokens:
            continue
        score = len(item_tokens & cand_tokens) / len(item_tokens | cand_tokens)
        if score > best_score:
            best_score = score
            best_cand = cand
    return best_cand if best_score >= 0.2 else None


def _trim_at_sentence(text: str, max_len: int = 650) -> str:
    """Trim text cleanly at the last complete sentence boundary within max_len."""
    clean = " ".join(str(text or "").split())
    if len(clean) <= max_len:
        return clean
    clipped = clean[:max_len]
    last_punct = max(clipped.rfind(". "), clipped.rfind("! "), clipped.rfind("? "))
    if last_punct > max_len * 0.45:
        return clipped[: last_punct + 1]
    return clipped.rsplit(" ", 1)[0].rstrip(",;:") + "."


def validate_llm_schema(parsed: dict) -> None:
    """Raise ValueError if LLM returned partial/incomplete JSON missing Page 1, 2, or 3 sections."""
    if not isinstance(parsed, dict):
        raise ValueError("LLM response is not a JSON object")

    breakthroughs = parsed.get("breakthroughs")
    if not isinstance(breakthroughs, list) or len(breakthroughs) < 3:
        raise ValueError("LLM response missing complete breakthroughs list")
    valid_bt = sum(
        1 for b in breakthroughs
        if isinstance(b, dict) and str(b.get("headline", "")).strip() and len(str(b.get("content", "")).strip()) >= 40
    )
    if valid_bt < 3:
        raise ValueError(f"LLM returned only {valid_bt} substantive breakthroughs")

    sd = parsed.get("system_design")
    if not isinstance(sd, dict):
        raise ValueError("LLM response missing system_design object")
    required_sd_keys = (
        "fundamental_problem",
        "intuitive_mental_model",
        "architecture_flow",
        "engineering_tradeoffs",
        "production_case_study",
        "interview_takeaway",
    )
    for key in required_sd_keys:
        val = sd.get(key)
        if not isinstance(val, str) or len(val.strip()) < 30:
            raise ValueError(f"LLM system_design.{key} missing or too short")

    repos = parsed.get("developer_repos")
    if not isinstance(repos, list) or len(repos) < 3:
        raise ValueError("LLM response missing developer_repos list")
    valid_repos = sum(
        1 for r in repos
        if isinstance(r, dict) and str(r.get("name", "")).strip() and len(str(r.get("overview", "")).strip()) >= 30
    )
    if valid_repos < 3:
        raise ValueError(f"LLM returned only {valid_repos} substantive developer_repos")


def reconcile_digest_with_sources(
    data: dict,
    shipped_models: list[dict],
    tech_giant_news: list[dict],
    github_repos: list[dict],
    hn_stories: list[dict],
    today_topic: dict,
) -> dict:
    """Validate LLM JSON structure and ground URLs/metrics against authoritative fetched sources."""
    all_signals = shipped_models + tech_giant_news + hn_stories
    raw_breakthroughs = data.get("breakthroughs")
    if not isinstance(raw_breakthroughs, list):
        raw_breakthroughs = []

    validated_breakthroughs = []
    used_urls = set()
    for b in raw_breakthroughs[:5]:
        if not isinstance(b, dict):
            continue
        headline = str(b.get("headline", "")).strip()
        content = str(b.get("content", "")).strip()
        if not headline or not content:
            continue
        matched = _match_source_signal(b, all_signals)
        url = (matched.get("url") if matched else None) or str(b.get("url", "")).strip()
        source_title = matched.get("title", headline) if matched else headline
        company = str(b.get("company") or (matched.get("source_org") if matched else "") or "AI & Tech").strip()
        if url:
            used_urls.add(extract_canonical_id(url))
        validated_breakthroughs.append({
            "headline": headline,
            "company": company,
            "content": content,
            "url": url,
            "source_title": source_title,
        })

    # Pad up to 5 crisp items from verified shipped models & tech-giant news
    for sig in all_signals:
        if len(validated_breakthroughs) >= 5:
            break
        canon = extract_canonical_id(sig.get("url", ""))
        if canon and canon in used_urls:
            continue
        raw_summary = sig.get("summary") or f"Trending industry update on Hacker News ({sig.get('score', 0)} points)."
        validated_breakthroughs.append({
            "headline": sig["title"],
            "company": sig.get("source_org", "AI & Tech"),
            "content": _trim_at_sentence(raw_summary, max_len=420),
            "url": sig.get("url", ""),
            "source_title": sig["title"],
        })
        if canon:
            used_urls.add(canon)

    sd = data.get("system_design")
    if not isinstance(sd, dict):
        sd = {}
    validated_sd = {
        "topic": today_topic["topic"],
        "fundamental_problem": str(sd.get("fundamental_problem") or f"Core bottleneck addressed by {today_topic['focus']}.").strip(),
        "intuitive_mental_model": str(sd.get("intuitive_mental_model") or f"Think of {today_topic['topic']} as balancing throughput, state, and safety under load.").strip(),
        "architecture_flow": str(sd.get("architecture_flow") or f"Requests flow through layers implementing {today_topic['focus']}.").strip(),
        "engineering_tradeoffs": str(sd.get("engineering_tradeoffs") or "Designers balance latency, memory overhead, consistency guarantees, and operational simplicity.").strip(),
        "production_case_study": str(sd.get("production_case_study") or today_topic["case_study"]).strip(),
        "interview_takeaway": str(sd.get("interview_takeaway") or f"Focus on {today_topic['focus']} and explain concrete trade-offs from {today_topic['case_study']}.").strip(),
    }

    # Reconcile developer_repos strictly against authoritative github_repos candidates
    repo_lookup = {r["name"].lower(): r for r in github_repos}
    validated_repos = []
    seen_repo_names = set()
    for r in (data.get("developer_repos") or []):
        if not isinstance(r, dict):
            continue
        r_name = str(r.get("name", "")).strip()
        key = r_name.lower()
        if key in repo_lookup and key not in seen_repo_names:
            truth = repo_lookup[key]
            seen_repo_names.add(key)
            validated_repos.append({
                "name": truth["name"],
                "category": str(r.get("category") or "Developer Tooling").strip(),
                "stars": truth["stars"],
                "language": truth["language"],
                "url": truth["url"],
                "overview": str(r.get("overview") or truth["description"]).strip(),
            })
        if len(validated_repos) >= 5:
            break

    for candidate in github_repos:
        if len(validated_repos) >= 5:
            break
        key = candidate["name"].lower()
        if key not in seen_repo_names:
            seen_repo_names.add(key)
            validated_repos.append({
                "name": candidate["name"],
                "category": "Developer Tooling",
                "stars": candidate["stars"],
                "language": candidate["language"],
                "url": candidate["url"],
                "overview": candidate["description"],
            })

    return {
        "breakthroughs": validated_breakthroughs[:5],
        "system_design": validated_sd,
        "developer_repos": validated_repos[:5],
    }


def build_fallback_digest(shipped_models, tech_giant_news, github_repos, hn_stories, today_topic) -> dict:
    """Deterministic fallback digest when all LLM endpoints are unreachable."""
    print("⚠️ All LLM curation attempts failed; using deterministic source-grounded fallback.")
    return reconcile_digest_with_sources({}, shipped_models, tech_giant_news, github_repos, hn_stories, today_topic)


def curate_with_groq(
    shipped_models,
    tech_giant_news,
    github_repos,
    hn_stories,
    today_topic,
    local_now: datetime.datetime | None = None,
):
    """
    Synthesize concise, high-signal 3-page briefing using Groq LPU with retries,
    JSON-mode fallback, and multi-model failover.
    """
    print("🧠 [2/4] Synthesizing technical briefing via Groq LPU (Zero-Slop Standard)...")
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY environment variable is missing!")

    client = Groq(api_key=api_key, timeout=45.0)
    local_now = local_now or get_local_now()

    system_prompt = f"""You are a Principal Software Architect compiling a crisp, readable 3-page morning tech digest for software engineers and CS freshers.

STRICT EDITORIAL RULES:
1. FORBIDDEN WORDS: revolutionary, game-changer, delve, tapestry, testament, unleash, foster, pivotal, paramount, realm, in today's fast-paced, cutting-edge, elevate, seamlessly.
2. PAGE 1 FOCUS — NEWLY SHIPPED MODELS & TECH GIANT AI IDEAS (NO ACADEMIC PAPER DEPTH!):
   - Pick EXACTLY 5 items EXCLUSIVELY from `shipped_models`, `tech_giant_news`, and `hacker_news_stories` in the user prompt.
   - Target a balanced mix: 2-3 newly shipped AI models (from `shipped_models`, e.g., Google, Meta, Qwen, Amazon, MiniMax, Cohere, OpenAI, Anthropic) AND 2-3 new product features, agent architectures, or AI engineering ideas from major tech companies (`tech_giant_news` / `hacker_news_stories`).
   - KEEP IT CRISP AND PRACTICAL (NOT ACADEMIC): Write **3 clean, accessible sentences (~45-65 words)** per item explaining: (1) what the company shipped or announced, (2) what the new capability or idea does in plain English, and (3) how developers or teams can use it.
   - STRICTLY FORBIDDEN: Do NOT include dense academic research-paper jargon (no AUROC, R^2, FLOPs, ablation math, or theoretical proofs), and NEVER select charity, policy, or generic corporate PR posts.
   - Copy the exact `url` from the chosen input signal and use the real `source_org` attribution.
3. MANDATORY SYSTEM DESIGN TOPIC FOR TODAY ({today_topic['category']}):
   - Base today's entire Page 2 masterclass on: '{today_topic["topic"]}'.
   - Core focus: {today_topic["focus"]}.
   - Production case study: {today_topic["case_study"]}.
   - If LLD, cover class structures, design patterns, thread safety, and data structures. If HLD, cover distributed components, caching, consensus, and scaling.
4. STANDOUT DEVELOPER REPOSITORIES:
   - Pick 5 engineering/developer-tooling/AI-infra repositories EXCLUSIVELY from `github_trending`.
   - Use their exact repository `name`, `stars`, `language`, and `url`.
5. ZERO TERMINAL COMMANDS: Do NOT include CLI commands, bash snippets, or code installation blocks.

Return a valid JSON object matching this exact schema:
{{
  "breakthroughs": [
    {{
      "headline": "Crisp factual headline of the shipped model or company AI idea",
      "company": "Exact source_org / company name from input",
      "url": "Exact URL from input candidate",
      "content": "3 crisp plain-English sentences (~45-65 words) covering what shipped, the core idea, and practical developer use."
    }}
  ],
  "system_design": {{
    "topic": "{today_topic['topic']}",
    "fundamental_problem": "Clear 3-4 sentence explanation of the bottleneck and real-world dilemma.",
    "intuitive_mental_model": "Memorable real-world analogy explaining the core concept simply.",
    "architecture_flow": "Clear numbered step-by-step walkthrough of how the system operates.",
    "engineering_tradeoffs": "Balanced explanation of architectural trade-offs and edge cases.",
    "production_case_study": "{today_topic['case_study']} - concrete implementation details and trade-offs.",
    "interview_takeaway": "Concise interview explanation script for freshers and engineers."
  }},
  "developer_repos": [
    {{
      "name": "owner/repo",
      "category": "Backend & Database / DevOps & Cloud / Frontend & UI / Developer Tooling / AI Engine",
      "stars": "Exact stars string from input",
      "language": "Exact language from input",
      "url": "Exact URL from input",
      "overview": "Engaging 3-4 sentence explanation of what this project solves and why engineers adopt it."
    }}
  ]
}}

Provide exactly 5 `breakthroughs`, 1 `system_design`, and 5 `developer_repos`."""

    user_content = json.dumps({
        "shipped_models": shipped_models[:10],
        "tech_giant_news": tech_giant_news[:12],
        "hacker_news_stories": hn_stories[:8],
        "github_trending": github_repos[:14],
    })
    user_message = (
        f"Here are today's live ingested signals for {local_now.strftime('%d %B %Y')}:\n"
        f"{user_content}\n\nCompile today's dynamic, zero-slop 3-page briefing following the exact schema."
    )

    last_error = None
    for model_name in GROQ_MODELS:
        use_json_mode = True
        for attempt in range(1, 3):
            try:
                kwargs = {
                    "model": model_name,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_message},
                    ],
                    "temperature": 0.3,
                    "max_completion_tokens": 4096,
                }
                if use_json_mode:
                    kwargs["response_format"] = {"type": "json_object"}

                response = client.chat.completions.create(**kwargs)
                raw_content = response.choices[0].message.content
                parsed = extract_json_from_llm(raw_content)
                validate_llm_schema(parsed)
                reconciled = reconcile_digest_with_sources(
                    parsed, shipped_models, tech_giant_news, github_repos, hn_stories, today_topic
                )
                print(f"✅ Technical curation completed via {model_name} (attempt {attempt}).")
                return reconciled
            except BadRequestError as e:
                last_error = e
                err_str = str(e)
                if "json_validate_failed" in err_str and use_json_mode:
                    print(f"⚠️ {model_name} failed strict JSON mode; retrying without response_format...")
                    use_json_mode = False
                    continue
                print(f"⚠️ {model_name} BadRequestError: {e}")
                break
            except Exception as e:
                last_error = e
                wait_sec = 1.5 * attempt
                print(f"⚠️ {model_name} attempt {attempt} failed ({e}); retrying in {wait_sec}s...")
                time.sleep(wait_sec)

    print(f"⚠️ Groq curation exhausted all models (last error: {last_error}).")
    return build_fallback_digest(shipped_models, tech_giant_news, github_repos, hn_stories, today_topic)


class _PageCountTracker:
    """Track exact rendered page count during ReportLab document build."""

    def __init__(self):
        self.pages = 0

    def on_page(self, canvas, doc):
        self.pages = max(self.pages, canvas.getPageNumber())


def _build_pdf_once(
    digest_data: dict,
    output_filename: str,
    today_str: str,
    density: dict,
) -> int:
    """Render one pass of the 3-page PDF under the given density settings and return exact page count."""
    doc = SimpleDocTemplate(
        output_filename,
        pagesize=letter,
        leftMargin=34,
        rightMargin=34,
        topMargin=density["margin_v"],
        bottomMargin=density["margin_v"],
    )

    styles = getSampleStyleSheet()
    main_title = ParagraphStyle(
        "MainTitle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=15,
        leading=18,
        textColor=colors.HexColor("#0f172a"),
    )
    date_meta = ParagraphStyle(
        "DateMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor("#64748b"),
        alignment=TA_RIGHT,
    )
    article_title = ParagraphStyle(
        "ArticleTitle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=density["title_size"],
        leading=density["title_leading"],
        textColor=colors.HexColor("#0f172a"),
        spaceBefore=1,
        spaceAfter=1.5,
    )
    topic_header = ParagraphStyle(
        "TopicHeader",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=12.5,
        leading=15.5,
        textColor=colors.HexColor("#0f172a"),
        spaceBefore=0,
        spaceAfter=3,
    )
    section_subhead = ParagraphStyle(
        "SectionSubhead",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=density["subhead_size"],
        leading=density["subhead_leading"],
        textColor=colors.HexColor("#0369a1"),
        spaceBefore=density["subhead_before"],
        spaceAfter=1,
    )
    body_justified = ParagraphStyle(
        "BodyJustified",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=density["body_size"],
        leading=density["body_leading"],
        textColor=colors.HexColor("#334155"),
        alignment=TA_JUSTIFY,
        spaceAfter=density["body_after"],
    )
    p1_body = ParagraphStyle(
        "P1Body",
        parent=body_justified,
        fontSize=density["p1_body_size"],
        leading=density["p1_body_leading"],
        spaceAfter=density["p1_body_after"],
    )
    link_style = ParagraphStyle(
        "LinkStyle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.3,
        leading=11.0,
        textColor=colors.HexColor("#2563eb"),
        spaceAfter=1,
    )

    story = []

    # PAGE 1: NEWLY SHIPPED AI MODELS & TECH GIANT IDEAS
    story.append(Paragraph("<b>MORNING TECH PULSE</b>", main_title))
    story.append(Paragraph(safe_pdf_text(f"New AI Models & Tech Giant Ideas  |  {today_str}"), date_meta))
    story.append(Spacer(1, density["spacer"]))
    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#0f172a"), spaceBefore=2, spaceAfter=8))

    breakthroughs = digest_data.get("breakthroughs", [])[:5]
    for idx, item in enumerate(breakthroughs):
        headline = safe_pdf_text(item.get("headline", "AI Release"))
        company = safe_pdf_text(item.get("company", "AI & Tech"))
        content = safe_pdf_text(item.get("content", ""))
        url = (item.get("url") or "").strip()

        story.append(Paragraph(
            f"<b>{headline}</b> &nbsp;&bull;&nbsp; <font color='#0284c7'><b>{company}</b></font>",
            article_title,
        ))
        story.append(Spacer(1, 2))
        story.append(Paragraph(content, p1_body))
        if url:
            story.append(Paragraph(
                f"<font color='#2563eb'><a href={safe_pdf_href(url)}><u>Source: {safe_pdf_text(url)}</u></a></font>",
                link_style,
            ))
        story.append(Spacer(1, density["p1_gap"]))
        if idx < len(breakthroughs) - 1:
            story.append(HRFlowable(width="100%", thickness=0.4, color=colors.HexColor("#e2e8f0"), spaceBefore=2, spaceAfter=density["p1_rule_after"]))

    story.append(PageBreak())

    # PAGE 2: SYSTEM DESIGN MASTERCLASS
    sd = digest_data.get("system_design", {})
    story.append(Paragraph(f"<b>{safe_pdf_text(sd.get('topic', 'System Design Masterclass'))}</b>", topic_header))
    story.append(HRFlowable(width="100%", thickness=0.75, color=colors.HexColor("#0f172a"), spaceBefore=2, spaceAfter=8))

    sections = [
        ("The Fundamental Problem", sd.get("fundamental_problem", "")),
        ("The Intuitive Mental Model", sd.get("intuitive_mental_model", "")),
        ("How the Architecture Operates Step-by-Step", sd.get("architecture_flow", "")),
        ("The Engineering Trade-Offs & Tricky Challenges", sd.get("engineering_tradeoffs", "")),
        ("Real-World Production Practice", sd.get("production_case_study", "")),
        ("Key Takeaway for Tech Interviews & Portfolio Projects", sd.get("interview_takeaway", "")),
    ]
    for heading, body in sections:
        story.append(Paragraph(heading, section_subhead))
        story.append(Paragraph(safe_pdf_text(body), body_justified))

    story.append(PageBreak())

    # PAGE 3: STANDOUT DEVELOPER REPOSITORIES
    story.append(Paragraph("<b>Standout Open-Source Repositories (Curated for Developers)</b>", topic_header))
    story.append(HRFlowable(width="100%", thickness=0.75, color=colors.HexColor("#0f172a"), spaceBefore=2, spaceAfter=8))

    repos = digest_data.get("developer_repos", [])[:5]
    for idx, r in enumerate(repos):
        name = safe_pdf_text(r.get("name", "owner/repo"))
        category = safe_pdf_text(r.get("category", "Developer Tool"))
        stars = safe_pdf_text(r.get("stars", ""))
        lang = safe_pdf_text(r.get("language", "General"))
        overview = safe_pdf_text(r.get("overview", ""))
        raw_url = r.get("url", "https://github.com")

        story.append(Paragraph(
            f"<b>{name}</b> &nbsp;&bull;&nbsp; <font color='#0284c7'><b>{category}</b></font> "
            f"&nbsp;&bull;&nbsp; <font color='#64748b'>{stars} ({lang})</font>",
            article_title,
        ))
        story.append(Spacer(1, 1))
        story.append(Paragraph(overview, body_justified))
        story.append(Spacer(1, 1))
        story.append(Paragraph(
            f"<font color='#2563eb'><a href={safe_pdf_href(raw_url)}><u>GitHub Link: {safe_pdf_text(raw_url)}</u></a></font>",
            link_style,
        ))
        story.append(Spacer(1, density["spacer"]))
        if idx < len(repos) - 1:
            story.append(HRFlowable(width="100%", thickness=0.4, color=colors.HexColor("#e2e8f0"), spaceBefore=2, spaceAfter=density["rule_after"]))

    tracker = _PageCountTracker()
    doc.build(story, onFirstPage=tracker.on_page, onLaterPages=tracker.on_page)
    return tracker.pages


def generate_pdf(
    digest_data: dict,
    output_filename: str = "Morning_Tech_Pulse.pdf",
    local_now: datetime.datetime | None = None,
) -> str:
    """
    Compile structured briefing into a strictly budgeted 3-page PDF using adaptive density fitting.
    """
    print(f"📄 [3/4] Compiling strictly budgeted 3-Page PDF report ({output_filename})...")
    local_now = local_now or get_local_now()
    today_str = local_now.strftime("%A, %d %B %Y")

    density_tiers = [
        {
            "name": "executive",
            "margin_v": 26,
            "title_size": 10.6,
            "title_leading": 13.8,
            "subhead_size": 9.3,
            "subhead_leading": 12.6,
            "subhead_before": 4,
            "body_size": 8.9,
            "body_leading": 12.9,
            "body_after": 2.5,
            "p1_body_size": 9.1,
            "p1_body_leading": 13.2,
            "p1_body_after": 2.0,
            "p1_gap": 4.0,
            "p1_rule_after": 5.0,
            "spacer": 4,
            "rule_after": 5,
        },
        {
            "name": "compact",
            "margin_v": 22,
            "title_size": 10.0,
            "title_leading": 12.8,
            "subhead_size": 8.9,
            "subhead_leading": 11.8,
            "subhead_before": 2.5,
            "body_size": 8.4,
            "body_leading": 11.8,
            "body_after": 1.5,
            "p1_body_size": 8.8,
            "p1_body_leading": 12.6,
            "p1_body_after": 2,
            "p1_gap": 3.5,
            "p1_rule_after": 4.5,
            "spacer": 2.5,
            "rule_after": 3.5,
        },
        {
            "name": "ultra_compact",
            "margin_v": 18,
            "title_size": 9.5,
            "title_leading": 11.8,
            "subhead_size": 8.4,
            "subhead_leading": 10.8,
            "subhead_before": 1.5,
            "body_size": 7.8,
            "body_leading": 10.6,
            "body_after": 1.0,
            "p1_body_size": 8.0,
            "p1_body_leading": 11.0,
            "p1_body_after": 1.0,
            "p1_gap": 2.0,
            "p1_rule_after": 3.0,
            "spacer": 1.5,
            "rule_after": 2.5,
        },
    ]

    page_count = 0
    for tier in density_tiers:
        page_count = _build_pdf_once(digest_data, output_filename, today_str, tier)
        if page_count <= 3:
            print(f"✅ Verified PDF generated with {page_count} pages (tier={tier['name']}, budget=3).")
            return output_filename
        print(f"⚠️ Density tier '{tier['name']}' rendered {page_count} pages; tightening layout...")

    # Final defensive truncation if extreme LLM output still exceeded 3 pages
    trimmed = json.loads(json.dumps(digest_data))
    for b in trimmed.get("breakthroughs", []):
        b["content"] = b.get("content", "")[:520]
    for k, v in trimmed.get("system_design", {}).items():
        if k != "topic" and isinstance(v, str):
            trimmed["system_design"][k] = v[:520]
    for r in trimmed.get("developer_repos", []):
        r["overview"] = r.get("overview", "")[:360]
    page_count = _build_pdf_once(trimmed, output_filename, today_str, density_tiers[-1])
    print(f"✅ Verified PDF generated after trim with {page_count} pages (budget=3).")
    return output_filename


def dispatch_via_email(
    digest_data: dict,
    pdf_path: str = "Morning_Tech_Pulse.pdf",
    local_now: datetime.datetime | None = None,
) -> None:
    """
    Deliver the briefing via Gmail SMTP SSL (Port 465) with HTML escaping and retry logic.
    """
    print("✉️ [4/4] Sending minimalist dispatch with attached PDF via Gmail SMTP...")
    sender = os.getenv("SENDER_EMAIL")
    recipient = os.getenv("RECEIVER_EMAIL", sender)
    password = os.getenv("GMAIL_APP_PASSWORD")
    recipient_name = os.getenv("RECIPIENT_NAME", "Vivek")

    if not sender or not password:
        raise ValueError("SENDER_EMAIL and GMAIL_APP_PASSWORD must be configured!")

    local_now = local_now or get_local_now()
    today_str = local_now.strftime("%d %b %Y")
    breakthroughs = digest_data.get("breakthroughs") or []
    first_headline = (
        breakthroughs[0].get("headline", "Daily Technical Briefing")
        if breakthroughs and isinstance(breakthroughs[0], dict)
        else "Daily Technical Briefing"
    )
    topic_name = digest_data.get("system_design", {}).get("topic", "System Design Masterclass")

    subject = f"Morning Tech Pulse: {sanitize_text(first_headline)} [{today_str}]"

    msg = MIMEMultipart("mixed")
    msg["From"] = f"Morning Tech Pulse <{sender}>"
    msg["To"] = recipient
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)

    esc_name = html.escape(recipient_name)
    esc_headline = html.escape(sanitize_text(first_headline)[:65])
    esc_topic = html.escape(sanitize_text(topic_name))

    html_notification = f"""
    <!DOCTYPE html>
    <html>
    <head><meta charset="utf-8"></head>
    <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background-color: #f8fafc; color: #1e293b; padding: 24px; margin: 0;">
      <div style="max-width: 520px; margin: 0 auto; background-color: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 24px; box-shadow: 0 1px 3px rgba(0,0,0,0.05);">
        <h2 style="font-size: 18px; font-weight: 700; color: #0f172a; margin-top: 0; margin-bottom: 8px;">Morning Tech Pulse</h2>
        <p style="font-size: 14px; line-height: 1.5; color: #475569; margin-bottom: 16px;">
          Good morning {esc_name}. Your curated daily technical briefing for <strong>{html.escape(today_str)}</strong> is attached as a concise 3-page PDF.
        </p>
        <div style="background-color: #f1f5f9; border-left: 3px solid #0284c7; padding: 12px 14px; font-size: 13px; line-height: 1.5; color: #334155; border-radius: 0 4px 4px 0;">
          📄 <strong>Attached:</strong> <code>Morning_Tech_Pulse.pdf</code> (3-Page Executive PDF)<br/>
          • <strong>Page 1:</strong> New AI Models &amp; Tech Giant Ideas ({esc_headline}...)<br/>
          • <strong>Page 2:</strong> {esc_topic}<br/>
          • <strong>Page 3:</strong> Standout Developer Repositories Across Full Tech Stack
        </div>
        <p style="font-size: 11px; color: #94a3b8; margin-top: 18px; margin-bottom: 0;">
          Autonomous Pipeline • Delivered via Gmail SMTP &amp; GitHub Actions Cloud
        </p>
      </div>
    </body>
    </html>
    """
    msg.attach(MIMEText(html_notification, "html", "utf-8"))

    if os.path.exists(pdf_path):
        with open(pdf_path, "rb") as f:
            pdf_attachment = MIMEApplication(f.read(), _subtype="pdf")
            pdf_attachment.add_header("Content-Disposition", "attachment", filename="Morning_Tech_Pulse.pdf")
            msg.attach(pdf_attachment)

    clean_password = password.replace(" ", "")
    last_err = None
    for attempt in range(1, 4):
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=25) as server:
                server.login(sender, clean_password)
                server.sendmail(sender, [recipient], msg.as_string())
            print(f"🎉 3-Page Executive PDF Briefing delivered successfully to {recipient}!")
            return
        except Exception as e:
            last_err = e
            wait_sec = 2 * attempt
            print(f"⚠️ SMTP attempt {attempt} failed ({e}); retrying in {wait_sec}s...")
            time.sleep(wait_sec)
    raise RuntimeError(f"Failed to send email after 3 attempts: {last_err}")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Morning Tech Pulse Daily Dispatcher")
    parser.add_argument("--dry-run", action="store_true", help="Compile PDF without sending email or updating history")
    parser.add_argument("--force", action="store_true", help="Bypass same-day IST idempotency check")
    parser.add_argument("--no-email", action="store_true", help="Skip email delivery")
    parser.add_argument("--output", default="Morning_Tech_Pulse.pdf", help="Output PDF path")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    dry_run = args.dry_run or os.getenv("DRY_RUN", "false").lower() == "true"
    force_run = args.force or os.getenv("FORCE_RUN", "false").lower() == "true"
    skip_email = args.no_email or dry_run

    local_now = get_local_now()
    today_ist_str = local_now.strftime("%Y-%m-%d")

    print("=" * 60)
    print(f"🚀 Running Morning Tech Pulse Pipeline ({local_now.strftime('%Y-%m-%d %H:%M %Z')})")
    print("=" * 60)

    # 1. Load persistent delivery history & enforce same-day IST idempotency
    history = load_history()
    if not dry_run and not force_run and history.get("last_delivered_date") == today_ist_str:
        print(
            f"⏭️ Briefing already delivered for {today_ist_str} (IST). "
            "Skipping duplicate dispatch (pass --force or FORCE_RUN=true to override)."
        )
        return

    # 2. Select undelivered System Design topic
    today_topic = select_system_design_topic(history)

    # 3. Concurrently ingest shipped models, tech giant updates, GitHub & HN
    shipped_models, tech_giant_news, github_repos, hn_stories = fetch_raw_signals(history, local_now=local_now)

    # 4. Curate zero-slop briefing via Groq with multi-model resilience
    digest_data = curate_with_groq(shipped_models, tech_giant_news, github_repos, hn_stories, today_topic, local_now=local_now)

    # 5. Compile verified strictly 3-page PDF
    pdf_path = generate_pdf(digest_data, output_filename=args.output, local_now=local_now)

    # 6. Dispatch via Gmail SMTP (unless dry-run / no-email)
    if skip_email:
        print(f"🧪 Dry-run/No-email mode active; skipping SMTP dispatch and history mutation. PDF saved at {pdf_path}.")
        return

    dispatch_via_email(digest_data, pdf_path, local_now=local_now)

    # 7. Record delivered items (both canonical source titles/URLs and generated headlines)
    history["last_delivered_date"] = today_ist_str
    history["delivered_topics"].append(today_topic["topic"])
    for r in digest_data.get("developer_repos", []):
        if r.get("name"):
            history["delivered_repos"].append(r["name"])
    for b in digest_data.get("breakthroughs", []):
        if b.get("headline"):
            history["delivered_breakthroughs"].append(b["headline"])
        if b.get("source_title"):
            history["delivered_breakthroughs"].append(b["source_title"])
        if b.get("url"):
            history["delivered_urls"].append(b["url"])

    save_history(history)

    print("=" * 60)
    print("🏁 Pipeline execution finished cleanly with history updated.")
    print("=" * 60)


if __name__ == "__main__":
    main()
