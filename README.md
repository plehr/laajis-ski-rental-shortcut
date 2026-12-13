# Laajis Ski Rental Shortcut

An Apple Shortcut that books a STANDARD alpine ski set plus helmet at the
[Laajis rental shop](https://vuokraamo.laajis.fi/products/standard-laskettelusetti?lang=en) (Jyväskylä, Finland)
when you arrive at the ski resort. It's meant for season-pass holders whose discount code makes the rental free,
so you don't have to type in your details every day.

## What it does

1. Stops if it already booked today. At most one booking per day.
2. Checks with the shop's booking system that the rental shop is open right now.
3. Books from the next quarter hour until closing time: ski set (1 day) plus helmet.
4. Fills in your stored details and applies your discount code.
5. Confirms only if the total is exactly 0 €. Otherwise it stops without booking.

The day is locked before the final confirmation. If something goes wrong at that step, the shortcut won't
try again that day. Book manually instead.

## Setup

1. Build the shortcut on a Mac (needs macOS with the `shortcuts` command and an iCloud account for signing):

   ```bash
   python3 build_shortcut.py
   ```

   This writes `dist/Laajis Ski Rental.shortcut`.
2. AirDrop the file to your iPhone and import it. The shortcut asks once for your name, email, phone number,
   discount code and sizing details (level, weight, height, age, shoe size) and keeps them inside the shortcut.
   Your details are never part of this repository.
3. In the Shortcuts app, go to **Automation → New Automation → Arrive**:
   - Location: `Laajavuorentie 15, Jyväskylä` (the rental shop)
   - Radius: about **1.2 km**. The pistes span roughly 1.1 km × 0.5 km west of the shop.
   - Choose **Run Immediately** and select *Laajis Ski Rental*.

You can also run the shortcut by hand. The once-per-day rule still applies.

## How it works

The rental shop runs on the Twice Commerce storefront API (`server.twicecommerce.com/v1/storefront`).
The shortcut calls it directly with `Get Contents of URL`:

| Step | Endpoint |
| --- | --- |
| Opening hours / availability | `GET catalog/products/{id}/availability/range` |
| Cart | `POST cart/`, `POST cart/{id}/items`, `POST cart/{id}/addons` |
| Checkout | `POST checkout/`, `PATCH checkout/{id}` |
| Discount code | `POST checkout/{id}/discount-code` |
| Confirm | `POST checkout/{id}/confirm` |

The last booking date is kept in `iCloud Drive/Shortcuts/Laajis/last_booking.txt`. Delete that file to allow
another booking on the same day.

## Notes

- This is an unofficial project with no ties to Laajis or Twice Commerce. If the shop's API changes,
  the shortcut may stop working.
- Product, pricing and field IDs are hard-coded at the top of `build_shortcut.py`.
