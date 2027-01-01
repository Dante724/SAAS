// A time on its own ("15:00") shows in the field, as a date and time together always did.
import { expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
vi.mock("./Shell", () => ({ M: () => <i /> }));
import DateField from "./DateField";

it("shows a time that has no date", () => {
  render(<DateField mode="time" value="15:00" onChange={() => {}} label="New time" />);
  expect(screen.queryByText("Select time")).toBeNull();
  expect(screen.getByRole("button")).toHaveTextContent(/3:00|15:00/);
});
