import SwiftUI

struct PipelineCard: View {
    let jobs: [Job]
    let undeliveredAlerts: Int

    var body: some View {
        ForEach(jobs) { job in
            HStack {
                Circle()
                    .fill(MarketFormatting.tint(forJobStatus: job.status).color)
                    .frame(width: 8, height: 8)
                Text(job.jobName)
                Spacer()
                Text("\(job.status) · \(job.runDate)")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
        }
        Label("\(undeliveredAlerts.formatted()) undelivered alerts", systemImage: "bell")
            .foregroundStyle(.secondary)
    }
}
