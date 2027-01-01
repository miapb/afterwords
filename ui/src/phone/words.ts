/** The app's texts are written for a PC. The phone's build changes the words that are the only difference. */
const WORDS: [RegExp, string][] = [
  [/\b(this|This|your|Your|slow|slower) PC\b/g, '$1 phone'],
  [/\bthe PC's clock\b/g, "the phone's clock"],
]

export const forPhone = (text: string) => WORDS.reduce((said, [pc, phone]) => said.replace(pc, phone), text)
