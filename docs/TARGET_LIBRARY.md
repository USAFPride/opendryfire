# Target Library guide

The Target Library lets you trace and correct target geometry against a reference image. Imported image pixels are not assumed to represent physical size. The original reference image is retained; edits change the saved geometry only. Corrected geometry may therefore look offset from an inaccurate or distorted background image.

## Set up a measured preset

1. Choose **Open reference…** to import a target image, including a photograph or scan that is not to scale. The image is the visual reference, not a measurement standard.
2. Establish physical dimensions for the printed target. In **Properties**, choose **Select Width**, click two points spanning a known horizontal dimension, enter its measured physical length, and confirm it. Repeat with **Select Height** for a vertical dimension. Use measurements from the actual printed target where possible.
3. Review **Artwork scale**. **Uniform X/Y scale** requires the horizontal and vertical measurements to imply matching pixel rates. **Independent X/Y scales** keeps each confirmed axis scale separate. If the rates disagree, choose independent scaling or correct the measurements; do not treat the warning as a physical correction.
4. Draw or select geometry. The object panel reports **Width** and **Height** using its `px`, `in`, or `mm` unit selector. These are geometry dimensions converted using the confirmed axis scales.

## Correct geometry

Select a rectangle, circle, or polygon and use **Width** and **Height** with the unit selector (`px`, `in`, or `mm`), then choose **Resize preview using dimensions**. A circle uses its diameter for Width and keeps a circular shape. Rectangles use independent width and height. Polygon points are resized about the geometry center. These changes affect the geometry preview, not the source image.

For placement, choose **Reference geometry** and **Geometry to reposition**. Enter signed **Center offset X** and **Center offset Y**, then choose **Apply position preview**. The values describe the moving geometry center relative to the reference center. Positive X is right; positive Y is downward in image coordinates. Negative values move left or upward. The center-offset report labels X and Y and uses the selected unit. With independent scales, X converts using the horizontal scale and Y using the vertical scale.

Unit switching converts the displayed offsets without moving geometry. Reapplying the same offsets places the geometry at the same location. Without confirmed valid X and Y scales, physical offset fields are cleared and physical repositioning is blocked; `px` positioning remains available.

Use **Undo** to reverse a preview edit. Review the overlay in the editor, then choose **Save** to store the corrected preset. Unsaved preview corrections are not persisted.

## Recalibrate and verify alignment

After changing target geometry, revisit calibration and establish the target coordinates against the physical target again. Then check the projected scoring overlay on the physical target. Confirm that the selected target and calibration are current and inspect the visible alignment across the target before relying on a session. A successful software preview alone does not establish physical alignment.

## Worked 1:1 IDPA example

For the recorded customized physical-acceptance IDPA artwork, the confirmed actual overall spans were **18 1/8 in across 253.75 px** and **30 3/4 in across 430.5 px**. Both imply **14 px/in**, or about **1.814 mm/px** on each axis. Enter these as the measured horizontal and vertical dimensions and choose **Uniform X/Y scale**. The supplied measurements are observations of that specific physical print, not a claim about a standardized IDPA target specification.

The factory preset preserves the original 565 × 771 image and its SHA-256 fingerprint. Do not crop, resize, translate, or regenerate this artwork to fit the saved geometry: preset points and calibration use source-image coordinates, and image changes can invalidate the fingerprint or make existing geometry and calibration incompatible. The recovered physical measurements, scales, scoring boundaries, and point metadata remain unchanged.

The recorded visible outer polygon measures about **330.34 px by 439.46 px**, which converts to about **23.60 in by 31.39 in** at the confirmed rate. The head-box rectangle is about **109.08 by 109.18 px**, or **7.79 by 7.80 in**. These geometry dimensions do not agree with the measured overall spans. The discrepancy is a reason to inspect and correct geometry against the physical target; do not change the actual measured spans to make the background image or existing geometry appear consistent.

The original reference image remains unchanged when geometry is corrected. If its crop, perspective, or proportions are inaccurate, corrected geometry may visibly fail to follow the image. Verify the result against the physical target and its projected overlay.
