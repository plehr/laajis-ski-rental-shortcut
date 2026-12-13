#!/usr/bin/env python3
"""Generate (and sign) an Apple Shortcut that books a free Laajis ski rental with a season-pass discount code.

Personal details are not part of this file: the shortcut asks for them once on import.
"""
from __future__ import annotations

import argparse
import plistlib
import re
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

API = "https://server.twicecommerce.com/v1/storefront"
ORIGIN = "https://vuokraamo.laajis.fi"
LOCATION_ID = "99d10a9d-dca8-4d78-9548-dcf254db70ba"
SKI_SET_ID = "37727af8-f947-401b-ba29-6edcd62bbfcf"
PRICING_ROW_ONE_DAY = "f67ee9df-6807-4fed-9e43-3b5e297f2f92"
HELMET_ADDON_ID = "0aca2adb-0cf6-4650-8c66-48feeccb98e3"
HELMET_PRICE_CENTS = 600
TERMS_CONSENT_ID = "laajis-terms"
STATE_FILE = "Laajis/last_booking.txt"
NOTIFICATION_TITLE = "Laajis ski rental"


@dataclass(frozen=True)
class SizingField:
    field_id: str
    name: str
    attribute_id: str
    variable: str
    is_text: bool = False

    def value(self) -> str:
        return f'"«{self.variable}»"' if self.is_text else f"«{self.variable}»"


SIZING_FIELDS = (
    SizingField("8db5a350-3fcb-41aa-a7ed-028bac3f00d0", "Experience level",
                "9539a871-4f6f-45da-85a6-590d42af74ca", "Level", is_text=True),
    SizingField("bde0b31a-1cf5-4b46-b0a9-bfeb04a7462a", "Weight (kg)",
                "b98c3674-d82b-4a15-90f0-22d6e31e45dc", "Weight"),
    SizingField("5f2bcb9e-96a8-40c4-b0c5-1dd09e55d047", "Height (cm)",
                "8ada80eb-2a09-404c-ba6c-17c9ade79721", "Height"),
    SizingField("74ba7f35-615c-4fe2-9a28-41d9e8b6f077", "Age (years)",
                "faa62337-9575-4315-9a3c-3a90e8bb50d0", "Age"),
    SizingField("73415298-30ab-40eb-a2af-cfe5dc20e0f7", "Shoe size EU",
                "58a4acc0-c033-4beb-b4e9-c77d669dda2b", "ShoeSize"),
)

# WFCondition codes used by the "If" action.
IS, IS_NOT, HAS_ANY_VALUE, HAS_NO_VALUE = 4, 5, 100, 101

VARIABLE_PATTERN = re.compile(r"(«[^»]+»)")


def new_uuid() -> str:
    return str(uuid.uuid4()).upper()


def variable(name: str) -> dict:
    return {"Type": "Variable", "VariableName": name}


def attachment(name: str) -> dict:
    return {"Value": variable(name), "WFSerializationType": "WFTextTokenAttachment"}


def token_string(text: str) -> str | dict:
    """Build a Shortcuts text field; «Name» inserts the named variable."""
    string, attachments = "", {}
    for part in VARIABLE_PATTERN.split(text):
        if part.startswith("«"):
            offset = len(string.encode("utf-16-le")) // 2
            attachments[f"{{{offset}, 1}}"] = variable(part[1:-1])
            string += "￼"
        else:
            string += part
    if not attachments:
        return text
    return {"Value": {"string": string, "attachmentsByRange": attachments},
            "WFSerializationType": "WFTextTokenString"}


class ShortcutBuilder:
    def __init__(self) -> None:
        self.actions: list[dict] = []
        self.import_questions: list[dict] = []

    # --- basic actions ---

    def add(self, identifier: str, **params) -> None:
        self.actions.append({"WFWorkflowActionIdentifier": f"is.workflow.actions.{identifier}",
                             "WFWorkflowActionParameters": params})

    def produce(self, identifier: str, store_as: str, **params) -> None:
        """Run an action and store its output in a named variable."""
        output_uuid = new_uuid()
        self.add(identifier, UUID=output_uuid, **params)
        self.add("setvariable", WFVariableName=store_as,
                 WFInput={"Value": {"Type": "ActionOutput", "OutputUUID": output_uuid, "OutputName": "Output"},
                          "WFSerializationType": "WFTextTokenAttachment"})

    def text(self, store_as: str, value: str) -> None:
        self.produce("gettext", store_as, WFTextActionText=token_string(value))

    def ask_on_import(self, store_as: str, question: str, default: str = "") -> None:
        self.import_questions.append({"ActionIndex": len(self.actions), "Category": "Parameter",
                                      "DefaultValue": default, "ParameterKey": "WFTextActionText",
                                      "Text": question})
        self.text(store_as, default)

    def value_for_key(self, store_as: str, source: str, key: str) -> None:
        self.produce("getvalueforkey", store_as, WFInput=attachment(source), WFDictionaryKey=key,
                     WFGetDictionaryValueType="Value")

    def first_item(self, store_as: str, source: str) -> None:
        self.produce("getitemfromlist", store_as, WFInput=attachment(source), WFItemSpecifier="First Item")

    def append_to(self, list_variable: str, source: str) -> None:
        self.add("appendvariable", WFVariableName=list_variable, WFInput=attachment(source))

    def calculate(self, store_as: str, source: str, operation: str, operand: float | str) -> None:
        operand_value = attachment(operand) if isinstance(operand, str) else operand
        self.produce("math", store_as, WFInput=attachment(source), WFMathOperation=operation,
                     WFMathOperand=operand_value)

    def format_date(self, store_as: str, source: str, pattern: str) -> None:
        self.produce("format.date", store_as, WFDate=token_string(f"«{source}»"),
                     WFDateFormatStyle="Custom", WFDateFormat=pattern)

    def adjust_date(self, store_as: str, source: str, operation: str, amount: float | str, unit: str) -> None:
        magnitude = attachment(amount) if isinstance(amount, str) else amount
        self.produce("adjustdate", store_as, WFDate=token_string(f"«{source}»"), WFAdjustOperation=operation,
                     WFDuration={"Value": {"Magnitude": magnitude, "Unit": unit},
                                 "WFSerializationType": "WFQuantityFieldValue"})

    def request(self, store_as: str, url: str, method: str = "GET", body_variable: str | None = None) -> None:
        headers = [{"WFItemType": 0, "WFKey": "Origin", "WFValue": ORIGIN}]
        params: dict = {"WFURL": token_string(url), "WFHTTPMethod": method, "ShowHeaders": True}
        if body_variable:
            headers.append({"WFItemType": 0, "WFKey": "Content-Type", "WFValue": "application/json"})
            params.update(WFHTTPBodyType="File", WFRequestVariable=attachment(body_variable))
        params["WFHTTPHeaders"] = {"Value": {"WFDictionaryFieldValueItems": headers},
                                   "WFSerializationType": "WFDictionaryFieldValue"}
        self.produce("downloadurl", store_as, **params)

    def notify(self, body: str) -> None:
        self.add("notification", WFNotificationActionTitle=NOTIFICATION_TITLE,
                 WFNotificationActionBody=token_string(body))

    def stop(self, message: str) -> None:
        self.notify(message)
        self.add("exit")

    def stop_on_api_error(self, response: str, step: str) -> None:
        self.value_for_key("ErrorCode", response, "code")
        with self.if_("ErrorCode", HAS_ANY_VALUE):
            self.value_for_key("ErrorMessage", response, "message")
            self.stop(f"{step} failed: «ErrorCode» – «ErrorMessage». Nothing booked.")

    # --- control flow ---

    def if_(self, source: str, condition: int, text: str | None = None, number: float | None = None) -> "_If":
        return _If(self, source, condition, text, number)

    def repeat_each(self, source: str) -> "_RepeatEach":
        return _RepeatEach(self, source)

    def to_plist(self) -> dict:
        return {
            "WFWorkflowActions": self.actions,
            "WFWorkflowClientVersion": "2605.0.5",
            "WFWorkflowMinimumClientVersion": 900,
            "WFWorkflowMinimumClientVersionString": "900",
            "WFWorkflowIcon": {"WFWorkflowIconStartColor": 463140863, "WFWorkflowIconGlyphNumber": 59511},
            "WFWorkflowImportQuestions": self.import_questions,
            "WFWorkflowInputContentItemClasses": [],
            "WFWorkflowOutputContentItemClasses": [],
            "WFWorkflowTypes": [],
            "WFWorkflowHasShortcutInputVariables": False,
            "WFQuickActionSurfaces": [],
        }


class _If:
    def __init__(self, builder: ShortcutBuilder, source: str, condition: int,
                 text: str | None, number: float | None) -> None:
        self.builder = builder
        self.group = new_uuid()
        self.params = {"GroupingIdentifier": self.group, "WFControlFlowMode": 0, "WFCondition": condition,
                       "WFInput": {"Type": "Variable", "Variable": attachment(source)}}
        if text is not None:
            self.params["WFConditionalActionString"] = token_string(text)
        if number is not None:
            self.params["WFNumberValue"] = number

    def __enter__(self) -> "_If":
        self.builder.add("conditional", **self.params)
        return self

    def otherwise(self) -> None:
        self.builder.add("conditional", GroupingIdentifier=self.group, WFControlFlowMode=1)

    def __exit__(self, *_exc) -> None:
        self.builder.add("conditional", GroupingIdentifier=self.group, WFControlFlowMode=2, UUID=new_uuid())


class _RepeatEach:
    def __init__(self, builder: ShortcutBuilder, source: str) -> None:
        self.builder = builder
        self.group = new_uuid()
        self.source = source

    def __enter__(self) -> None:
        self.builder.add("repeat.each", GroupingIdentifier=self.group, WFControlFlowMode=0,
                         WFInput=attachment(self.source))

    def __exit__(self, *_exc) -> None:
        self.builder.add("repeat.each", GroupingIdentifier=self.group, WFControlFlowMode=2, UUID=new_uuid())


def ask_for_details(b: ShortcutBuilder) -> None:
    b.ask_on_import("FirstName", "First name")
    b.ask_on_import("LastName", "Last name")
    b.ask_on_import("Email", "Email address")
    b.ask_on_import("Phone", "Phone number in international format, e.g. +491701234567")
    b.ask_on_import("DiscountCode", "Discount code (season pass)")
    b.ask_on_import("Level", "Experience level: beginner, intermediate, advanced or expert", "intermediate")
    b.ask_on_import("Weight", "Weight in kg")
    b.ask_on_import("Height", "Height in cm")
    b.ask_on_import("Age", "Age in years")
    b.ask_on_import("ShoeSize", "Shoe size EU")


def stop_if_booked_today(b: ShortcutBuilder) -> None:
    b.produce("date", "Now", WFDateActionMode="Current Date")
    b.format_date("Today", "Now", "yyyy-MM-dd")
    b.produce("documentpicker.open", "StateFile", WFGetFilePath=STATE_FILE,
              WFFileErrorIfNotFound=False, WFShowFilePicker=False)
    b.produce("detect.text", "LastBooking", WFInput=attachment("StateFile"))
    with b.if_("LastBooking", IS, text="«Today»"):
        b.stop("Already booked today.")


def compute_start_time(b: ShortcutBuilder) -> None:
    """Start = now + 1 min, rounded up to the next quarter hour, as UTC ISO string (the API only accepts 'Z')."""
    b.adjust_date("Base", "Now", "Add", 1, "min")
    b.format_date("MinuteText", "Base", "m")
    b.produce("detect.number", "Minute", WFInput=attachment("MinuteText"))
    b.calculate("Quarters", "Minute", "÷", 15)
    b.produce("round", "QuartersUp", WFInput=attachment("Quarters"), WFRoundMode="Always Round Up")
    b.calculate("RoundedMinute", "QuartersUp", "×", 15)
    b.calculate("MinutesToAdd", "RoundedMinute", "-", "Minute")
    b.adjust_date("StartLocal", "Base", "Add", "MinutesToAdd", "min")
    b.format_date("PickupTime", "StartLocal", "HH:mm")
    b.format_date("UtcOffsetText", "StartLocal", "x")
    # "Get Numbers from Input" does not read a leading "+", so strip it first.
    b.produce("text.replace", "UtcOffsetUnsigned", WFInput=attachment("UtcOffsetText"),
              WFReplaceTextFind="+", WFReplaceTextReplace="")
    b.produce("detect.number", "UtcOffsetHours", WFInput=attachment("UtcOffsetUnsigned"))
    b.calculate("UtcOffsetMinutes", "UtcOffsetHours", "×", 60)
    b.adjust_date("StartUtc", "StartLocal", "Subtract", "UtcOffsetMinutes", "min")
    b.format_date("StartZ", "StartUtc", "yyyy-MM-dd'T'HH:mm:00.000'Z'")
    b.adjust_date("SearchUntilUtc", "StartUtc", "Add", 16, "hr")
    b.format_date("SearchUntilZ", "SearchUntilUtc", "yyyy-MM-dd'T'HH:mm:00.000'Z'")


def find_closing_time(b: ShortcutBuilder) -> None:
    """Stop unless bookable now; the return time is the start of the first 'location_closed' slot."""
    b.request("Availability", f"{API}/catalog/products/{SKI_SET_ID}/availability/range"
                              f"?from=«StartZ»&to=«SearchUntilZ»&selectedVariants=%7B%7D"
                              f"&locationIds=%5B%22{LOCATION_ID}%22%5D&purchaseType=booking&channel=online")
    b.value_for_key("Slots", "Availability", "availability")
    b.first_item("FirstSlot", "Slots")
    b.value_for_key("FirstSlotTotal", "FirstSlot", "total")
    b.value_for_key("FirstSlotReason", "FirstSlotTotal", "reason")
    with b.if_("FirstSlotReason", HAS_ANY_VALUE):
        b.stop("Not bookable right now («FirstSlotReason», checked from «StartZ», UTC offset «UtcOffsetMinutes» min). "
               "Nothing booked.")
    with b.repeat_each("Slots"):
        b.value_for_key("SlotTotal", "Repeat Item", "total")
        b.value_for_key("SlotReason", "SlotTotal", "reason")
        with b.if_("SlotReason", IS, text="location_closed"):
            b.value_for_key("SlotStart", "Repeat Item", "start")
            b.append_to("ClosedSlotStarts", "SlotStart")
    b.first_item("EndZ", "ClosedSlotStarts")
    with b.if_("EndZ", HAS_NO_VALUE):
        b.stop("Could not determine closing time. Nothing booked.")


def fill_cart(b: ShortcutBuilder) -> None:
    b.text("CartBody", '{"channel":"online"}')
    b.request("Cart", f"{API}/cart/", "POST", "CartBody")
    b.value_for_key("CartId", "Cart", "id")

    b.text("SkiSetBody", f'{{"listingId":"{SKI_SET_ID}","selectedVariants":{{}},"quantity":1,"type":"booking",'
                         f'"pricingRowId":"{PRICING_ROW_ONE_DAY}",'
                         f'"booking":{{"start":"«StartZ»","end":"«EndZ»","type":"fixed"}}}}')
    b.request("CartWithSkiSet", f"{API}/cart/«CartId»/items?lang=en", "POST", "SkiSetBody")
    b.stop_on_api_error("CartWithSkiSet", "Adding the ski set")
    b.value_for_key("CartItems", "CartWithSkiSet", "items")
    b.first_item("SkiSetItem", "CartItems")
    b.value_for_key("SkiSetItemId", "SkiSetItem", "id")

    b.text("HelmetBody", f'{{"cartItemId":"«SkiSetItemId»","catalogAddonId":"{HELMET_ADDON_ID}",'
                         f'"quantity":1,"price":{HELMET_PRICE_CENTS}}}')
    b.request("CartWithHelmet", f"{API}/cart/«CartId»/addons?lang=en", "POST", "HelmetBody")
    b.stop_on_api_error("CartWithHelmet", "Adding the helmet")


def create_checkout(b: ShortcutBuilder) -> None:
    b.text("CheckoutBody", f'{{"cartId":"«CartId»","locationId":"{LOCATION_ID}"}}')
    b.request("Checkout", f"{API}/checkout/?lang=en", "POST", "CheckoutBody")
    b.stop_on_api_error("Checkout", "Creating the checkout")
    b.value_for_key("CheckoutId", "Checkout", "id")
    b.value_for_key("CheckoutItems", "Checkout", "items")

    # The cart id is a fresh UUID, so it doubles as the client-generated customer id.
    field_values = ",".join(f'{{"fieldId":"{f.field_id}","name":"{f.name}","value":{f.value()}}}'
                            for f in SIZING_FIELDS)
    attributes = ",".join(f'"{f.attribute_id}":{f.value()}' for f in SIZING_FIELDS)

    with b.repeat_each("CheckoutItems"):
        b.value_for_key("ItemId", "Repeat Item", "id")
        b.value_for_key("ItemListingId", "Repeat Item", "listingId")
        with b.if_("ItemListingId", IS, text=SKI_SET_ID) as condition:
            b.text("ItemJson", f'{{"id":"«ItemId»","checkoutCustomerId":"«CartId»","fieldValues":[{field_values}]}}')
            condition.otherwise()
            b.text("ItemJson", '{"id":"«ItemId»","checkoutCustomerId":"«CartId»","fieldValues":[]}')
        b.append_to("ItemJsonList", "ItemJson")
    b.produce("text.combine", "ItemsJson", WFInput=attachment("ItemJsonList"),
              WFTextSeparator="Custom", WFTextCustomSeparator=",")

    b.text("DetailsBody",
           f'{{"language":"en","locationId":"{LOCATION_ID}","customers":[{{"id":"«CartId»","isMainContact":true,'
           f'"firstName":"«FirstName»","lastName":"«LastName»","email":"«Email»","phone":"«Phone»",'
           f'"marketingConsent":false,"attributes":{{{attributes}}}}}],'
           f'"items":[«ItemsJson»],"consentAcceptances":{{"{TERMS_CONSENT_ID}":true}}}}')
    b.request("CheckoutWithDetails", f"{API}/checkout/«CheckoutId»?lang=en", "PATCH", "DetailsBody")
    b.stop_on_api_error("CheckoutWithDetails", "Saving your details")


def apply_discount_code(b: ShortcutBuilder) -> None:
    b.text("DiscountBody", '{"code":"«DiscountCode»"}')
    b.request("Discount", f"{API}/checkout/«CheckoutId»/discount-code?lang=en", "POST", "DiscountBody")
    b.stop_on_api_error("Discount", "Applying the discount code")
    b.value_for_key("DiscountedCheckout", "Discount", "checkout")
    b.value_for_key("DiscountedPricing", "DiscountedCheckout", "pricing")
    b.value_for_key("TotalCents", "DiscountedPricing", "total")
    with b.if_("TotalCents", IS_NOT, number=0):
        b.stop("Total after discount is not 0 € («TotalCents» cents). Nothing booked.")


def confirm_booking(b: ShortcutBuilder) -> None:
    b.text("ConfirmBody",
           f'{{"language":"en","price":{{"total":0,"currency":"EUR"}},'
           f'"clientData":{{"returnUrl":"{ORIGIN}/","origin":"{ORIGIN}"}},'
           f'"paymentData":{{"provider":"MANUAL","method":"PAY_STORE"}}}}')
    # Lock the day before confirming, so an unclear response can never lead to a second booking.
    b.text("StateText", "«Today»")
    b.add("documentpicker.save", WFInput=attachment("StateText"), WFAskWhereToSave=False,
          WFFileDestinationPath=STATE_FILE, WFSaveFileOverwrite=True)
    b.request("Confirmation", f"{API}/checkout/«CheckoutId»/confirm?lang=en", "POST", "ConfirmBody")
    b.value_for_key("ConfirmationStatus", "Confirmation", "status")
    with b.if_("ConfirmationStatus", IS, text="SUCCESS") as condition:
        b.notify("Booked: ski set + helmet, pick-up from «PickupTime». Confirmation follows by email.")
        condition.otherwise()
        b.produce("detect.text", "ConfirmationText", WFInput=attachment("Confirmation"))
        b.add("alert", WFAlertActionTitle="Laajis booking failed",
              WFAlertActionMessage=token_string("«ConfirmationText»"), WFAlertActionCancelButtonShown=False)


def build() -> dict:
    b = ShortcutBuilder()
    ask_for_details(b)
    stop_if_booked_today(b)
    compute_start_time(b)
    find_closing_time(b)
    fill_cart(b)
    create_checkout(b)
    apply_discount_code(b)
    confirm_booking(b)
    return b.to_plist()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dist/Laajis Ski Rental.shortcut"))
    parser.add_argument("--no-sign", action="store_true", help="only write the unsigned shortcut")
    args = parser.parse_args()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    unsigned = args.output.with_name(f"{args.output.stem}-unsigned.shortcut")
    unsigned.write_bytes(plistlib.dumps(build(), fmt=plistlib.FMT_BINARY))
    if args.no_sign:
        print(f"Wrote {unsigned}")
        return
    subprocess.run(["shortcuts", "sign", "--mode", "anyone", "--input", str(unsigned), "--output", str(args.output)],
                   check=True)
    unsigned.unlink()
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
