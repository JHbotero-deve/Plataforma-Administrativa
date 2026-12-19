# Product Analyzer

Backend and frontend for Central's Amazon/AliExpress offer catalog.

## Local setup

1. Copy `.env.example` to `.env`.
2. Configure Neon, the admin session, Amazon/AliExpress credentials and Telegram only when those integrations are enabled.
3. Start the local stack with `docker compose up -d --build`.
4. Run the automated tests with `pytest -q` from this directory.

## Application scope

Central discovers, imports, verifies, displays and publishes marketplace product information. It is not a merchant checkout: there is no cart, order management, invoice flow, payment gateway or internal sale.

Supported product sources are Amazon and AliExpress. Telegram is used to receive links and distribute eligible offers. Product cards display available images, gallery, description, variants, price, verified reference price, discount, seller and ratings when the source supplies those fields.

## Publication rules

A product is eligible only when all required fields have a verifiable source and the actual discount is at least 40%:

`discount = (verified_reference_price - current_price) / verified_reference_price * 100`

Missing or stale prices, unknown currency, incomplete image data, unsupported sources and discounts below 40% remain outside the public catalog. The application never fabricates a price, image, rating, review count, seller or product attribute.

## Administration

The administrative catalog lists active products independently of the publication cards. It supports reviewing details, publishing eligible offers, retiring products while preserving history, reordering published cards, reviewing affiliate clicks and registering commissions only when confirmed by the affiliate source.

The commission dashboard distinguishes clicks, confirmed conversions and commissions actually reported. It does not label estimated commissions or product prices as store revenue.

## Components

- `app/api.py`: FastAPI endpoints, catalog queries, affiliate click tracking and admin operations.
- `app/pricing.py`: discount validation and affiliate commission estimates.
- `app/publications.py`: publication cards, detail records, ordering and drafts.
- `app/main.py`: catalog revalidation and publication worker.
- `frontend/tienda.html`: public product catalog and detail modal.
- `frontend/producto.html`: complete product detail page.
- `frontend/index.html`: administrative catalog and publication dashboard.

Legacy SQL migrations for payment and order tables are retained as historical schema records. Their runtime modules, API routes and user-facing pages have been removed.

## Safety and source integrity

Use authorized marketplace APIs and public product information. Respect platform terms, rate limits, attribution and image-use requirements. Do not bypass logins, CAPTCHAs or access restrictions. Keep credentials out of Git and logs.
