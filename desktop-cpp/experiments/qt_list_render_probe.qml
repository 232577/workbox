import QtQuick
import QtQuick.Controls

ListView {
    id: projects
    width: 900
    height: 602
    model: rowModel
    property int labelPixels: 14
    property int jumpTo: 0
    onJumpToChanged: positionViewAtIndex(jumpTo, ListView.Beginning)
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOn }
    delegate: Item {
        id: row
        required property string display
        required property int index
        width: projects.width
        height: projects.labelPixels + 9
        ItemDelegate {
            anchors.fill: parent
            text: row.display
            highlighted: projects.currentIndex === row.index
            font.pixelSize: projects.labelPixels
        }
    }
}
