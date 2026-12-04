/** First non-transparent background walking up from the element, as a hex. */
const resolveBackground = (element: HTMLElement): string => {
  let node: HTMLElement | null = element;
  while (node) {
    const bg = getComputedStyle(node).backgroundColor;
    const m = bg.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
    if (m && (m[4] === undefined || parseFloat(m[4]) > 0)) {
      return "#" + [m[1], m[2], m[3]].map((n) => Number(n).toString(16).padStart(2, "0")).join("");
    }
    node = node.parentElement;
  }
  return "#ffffff";
};

/**
 * Capture a DOM element and save it as a single-page A4 portrait PDF. Content
 * taller than the page is shrunk to fit, so very long notes get small text.
 *
 * The page background follows the element's theme (white in light mode, the
 * dark surface in dark mode) so light-on-dark text is not lost on white.
 */
export const exportElementToPdf = async (
  element: HTMLElement,
  fileName: string,
): Promise<void> => {
  const html2canvas = (await import("html2canvas")).default;
  const { jsPDF } = await import("jspdf");

  const background = resolveBackground(element);
  const canvas = await html2canvas(element, {
    scale: 2,
    useCORS: true,
    allowTaint: true,
    backgroundColor: background,
    logging: false,
  });

  const pdf = new jsPDF({ orientation: "portrait", unit: "mm", format: "a4" });
  const pageWidth = 210;
  const pageHeight = 297;
  const margin = 8;
  const contentWidth = pageWidth - margin * 2;
  const contentHeight = pageHeight - margin * 2;

  // Scale the whole capture to fit one page: full width unless that would run
  // past the bottom, in which case shrink to the page height instead.
  const widthAtFullWidth = contentWidth;
  const heightAtFullWidth = (canvas.height / canvas.width) * contentWidth;
  const scale = heightAtFullWidth > contentHeight ? contentHeight / heightAtFullWidth : 1;
  const imgWidth = widthAtFullWidth * scale;
  const imgHeight = heightAtFullWidth * scale;

  pdf.setFillColor(background);
  pdf.rect(0, 0, pageWidth, pageHeight, "F");
  pdf.addImage(
    // JPEG keeps the file to a few hundred KB (PNG was ~8 MB) so it can be emailed.
    canvas.toDataURL("image/jpeg", 0.92),
    "JPEG",
    (pageWidth - imgWidth) / 2,
    margin,
    imgWidth,
    imgHeight,
  );

  pdf.save(fileName);
};

/** File-name-safe "<Player>_Intel_<YYYY-MM-DD>.pdf". */
export const intelPdfFileName = (playerName: string | null | undefined): string => {
  const safe = (playerName || "Intel").replace(/[^\w\- ]+/g, "").trim().replace(/\s+/g, "_");
  return `${safe || "Intel"}_Intel_${new Date().toISOString().split("T")[0]}.pdf`;
};
