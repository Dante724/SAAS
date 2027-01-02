import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { confirmDialog, selectDialog } from "./dialog";

describe("selectDialog required", () => {
  it("won't confirm without a choice, then resolves to the choice", async () => {
    let result: string | null | undefined;
    await act(async () => { selectDialog("Why?", ["Too expensive"], { required: true, confirmLabel: "Save reason" }).then((v) => { result = v; }); });
    const save = await screen.findByText("Save reason");
    await act(async () => { fireEvent.click(save); });
    expect(await screen.findByRole("alert")).toHaveTextContent("Choose one, or type your own, to continue.");
    expect(result).toBeUndefined();
    await act(async () => { fireEvent.click(screen.getByLabelText("Too expensive")); });
    await act(async () => { fireEvent.click(screen.getByText("Save reason")); });
    await waitFor(() => expect(result).toBe("Too expensive"));
  });

  it("still lets you back out", async () => {
    let result: string | null | undefined;
    await act(async () => { selectDialog("Why?", ["A"], { required: true }).then((v) => { result = v; }); });
    await act(async () => { fireEvent.click(await screen.findByText("Back")); });
    await waitFor(() => expect(result).toBeNull());
  });
});

describe("a question opened by a double click", () => {
  it("stays open: the second click of the pair lands beside the box and is not an answer", async () => {
    let result: boolean | undefined;
    await act(async () => { confirmDialog("Discard all 3 messages?").then((v) => { result = v; }); });
    const box = await screen.findByRole("alertdialog");
    const beside = box.querySelector('[aria-hidden="true"]') as HTMLElement;
    await act(async () => { fireEvent.click(beside, { detail: 2 }); });
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(result).toBeUndefined();
    // a click of its own beside the box still closes it, as before
    await act(async () => { fireEvent.click(beside, { detail: 1 }); });
    await waitFor(() => expect(result).toBe(false));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });
});
