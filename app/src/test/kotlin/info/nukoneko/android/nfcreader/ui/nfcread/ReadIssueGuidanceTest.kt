package info.nukoneko.android.nfcreader.ui.nfcread

import info.nukoneko.android.nfcreader.R
import info.nukoneko.android.nfcreader.model.entity.ReadIssue
import info.nukoneko.android.nfcreader.model.entity.ReadIssueKind
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@RunWith(RobolectricTestRunner::class)
class ReadIssueGuidanceTest {
    @Test
    fun ppse6a82GetsItsOwnExplanationWithoutTreatingOtherStatusAsTheSameCase() {
        assertEquals(
            R.string.issue_guidance_ppse_6a82,
            readIssueGuidanceResource(
                ReadIssue(ReadIssueKind.UNSUPPORTED_TECHNOLOGY, "APDU returned status word 6A82.", "SELECT PPSE"),
            ),
        )
        assertEquals(
            R.string.issue_guidance_apdu_status,
            readIssueGuidanceResource(
                ReadIssue(ReadIssueKind.UNSUPPORTED_TECHNOLOGY, "APDU returned status word 6A82.", "SELECT AID A0000000031010"),
            ),
        )
    }

    @Test
    fun reportedTransmitLimitUsesProtocolNeutralRequestGuidance() {
        assertEquals(
            R.string.issue_guidance_request_limit,
            readIssueGuidanceResource(
                ReadIssue(
                    ReadIssueKind.UNSUPPORTED_TECHNOLOGY,
                    "Read request exceeds Android's reported transmit limit.",
                    "block 0",
                ),
            ),
        )
        assertEquals(
            R.string.issue_guidance_request_limit,
            readIssueGuidanceResource(
                ReadIssue(
                    ReadIssueKind.UNSUPPORTED_TECHNOLOGY,
                    "APDU exceeds Android's reported transmit limit.",
                    "READ RECORD",
                ),
            ),
        )
    }

    @Test
    fun missingNfcAReaderIsScopedToThatTechnology() {
        val issue = ReadIssue(
            ReadIssueKind.UNSUPPORTED_TECHNOLOGY,
            "No Android technology reader is available for this tag technology.",
            "android.nfc.tech.NfcA",
        )

        assertEquals(R.string.issue_guidance_nfc_a_no_reader, readIssueGuidanceResource(issue))
        assertEquals(
            R.string.issue_guidance_unsupported,
            readIssueGuidanceResource(issue.copy(operation = "android.nfc.tech.IsoDep")),
        )
    }

    @Test
    fun connectionLossAndUnsupportedReaderHaveDifferentRetryGuidance() {
        assertEquals(
            R.string.issue_guidance_tag_lost,
            readIssueGuidanceResource(ReadIssue(ReadIssueKind.TAG_LOST, "Tag left the NFC field during reading.")),
        )
        assertEquals(
            R.string.issue_guidance_io_error,
            readIssueGuidanceResource(ReadIssue(ReadIssueKind.IO_ERROR, "I/O failed while reading the tag.")),
        )
        assertEquals(
            R.string.issue_guidance_unsupported,
            readIssueGuidanceResource(ReadIssue(ReadIssueKind.UNSUPPORTED_TECHNOLOGY, "No reader.")),
        )
    }

    @Test
    fun boundedIsoDepCoverageHasSeparateGuidanceFromPpseStatus() {
        assertEquals(
            R.string.issue_guidance_iso_dep_coverage,
            readIssueGuidanceResource(
                ReadIssue(
                    ReadIssueKind.COVERAGE_UNKNOWN,
                    "ISO-DEP applications define independent protocols; this bounded SELECT/GET DATA/READ RECORD profile is not a complete card dump.",
                ),
            ),
        )
        assertEquals(
            R.string.issue_guidance_coverage_unknown,
            readIssueGuidanceResource(ReadIssue(ReadIssueKind.COVERAGE_UNKNOWN, "Read cannot be marked complete without a known, fully covered range.")),
        )
    }
}
