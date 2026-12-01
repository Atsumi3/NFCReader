package info.nukoneko.android.nfcreader.ui.nfcread

import androidx.annotation.StringRes
import info.nukoneko.android.nfcreader.R
import info.nukoneko.android.nfcreader.model.entity.ReadIssue
import info.nukoneko.android.nfcreader.model.entity.ReadIssueKind

@StringRes
internal fun readIssueGuidanceResource(issue: ReadIssue): Int = when (issue.kind) {
    ReadIssueKind.UNSUPPORTED_TECHNOLOGY -> when {
        issue.operation == "SELECT PPSE" && issue.message.contains("6A82", ignoreCase = true) ->
            R.string.issue_guidance_ppse_6a82
        issue.operation == "android.nfc.tech.NfcA" && issue.message.startsWith("No Android technology reader") ->
            R.string.issue_guidance_nfc_a_no_reader
        issue.message.startsWith("APDU returned status word ") -> R.string.issue_guidance_apdu_status
        issue.message.contains("reported transmit limit") -> R.string.issue_guidance_request_limit
        issue.message.startsWith("NFC-V UID is not the expected 8-byte form") ->
            R.string.issue_guidance_nfcv_uid
        else -> R.string.issue_guidance_unsupported
    }
    ReadIssueKind.COVERAGE_UNKNOWN -> when {
        issue.message.startsWith("ISO-DEP applications define independent protocols") ->
            R.string.issue_guidance_iso_dep_coverage
        issue.operation == "SELECT PPSE" && issue.message.startsWith("PPSE did not advertise a valid AID") ->
            R.string.issue_guidance_ppse_no_aid
        else -> R.string.issue_guidance_coverage_unknown
    }
    ReadIssueKind.AUTHENTICATION_REQUIRED -> R.string.issue_guidance_authentication
    ReadIssueKind.IO_ERROR -> R.string.issue_guidance_io_error
    ReadIssueKind.TAG_LOST -> R.string.issue_guidance_tag_lost
    ReadIssueKind.INTERRUPTED -> R.string.issue_guidance_interrupted
    ReadIssueKind.RAW_LIMIT_REACHED -> R.string.issue_guidance_raw_limit
    ReadIssueKind.FIELD_LIMIT_REACHED -> R.string.issue_guidance_field_limit
    ReadIssueKind.DATA_REDACTED -> R.string.issue_guidance_data_redacted
    ReadIssueKind.BUDGET_EXHAUSTED -> R.string.issue_guidance_budget_exhausted
    ReadIssueKind.MALFORMED_RESPONSE -> R.string.issue_guidance_malformed_response
    ReadIssueKind.OTHER -> R.string.issue_guidance_other
}
