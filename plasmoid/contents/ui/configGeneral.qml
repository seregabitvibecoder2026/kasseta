import QtQuick
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami
import org.kde.kcmutils as KCM

KCM.SimpleKCM {
    property alias cfg_showBars: bars.checked
    property alias cfg_showTitle: title.checked
    property alias cfg_showProgress: progress.checked
    property alias cfg_titleWidth: width.value

    Kirigami.FormLayout {
        QQC2.CheckBox { id: bars; Kirigami.FormData.label: i18n("In the panel:"); text: i18n("Spectrum bars") }
        QQC2.CheckBox { id: title; text: i18n("Song title") }
        QQC2.CheckBox { id: progress; text: i18n("Progress line") }
        QQC2.SpinBox {
            id: width
            Kirigami.FormData.label: i18n("Title width:")
            from: 6; to: 30
            enabled: title.checked
        }
    }
}
