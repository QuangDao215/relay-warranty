// Small stdin/stdout bridge to the on-device model. No tools or file access here.
import Foundation
import FoundationModels

struct Request: Decodable {
    struct Field: Decodable {
        let name: String
        let choices: [String]
    }
    let instructions: String
    let prompt: String
    let fields: [Field]
}

do {
    let request = try JSONDecoder().decode(
        Request.self, from: FileHandle.standardInput.readDataToEndOfFile()
    )
    guard case .available = SystemLanguageModel.default.availability else {
        print("unavailable")
        exit(2)
    }
    let fields = request.fields.map { field in
        DynamicGenerationSchema.Property(
            name: field.name,
            schema: field.choices.isEmpty
                ? DynamicGenerationSchema(type: String.self)
                : DynamicGenerationSchema(name: field.name + "Value", anyOf: field.choices)
        )
    }
    let schema = try GenerationSchema(
        root: DynamicGenerationSchema(name: "Response", properties: fields), dependencies: []
    )
    let session = LanguageModelSession(instructions: request.instructions)
    let reply = try await session.respond(
        to: request.prompt, schema: schema,
        options: GenerationOptions(sampling: .greedy, maximumResponseTokens: 220)
    )
    print(reply.content.jsonString)
} catch {
    // Never print the prompt, tool evidence, or partial generations on failure.
    print("generation_failed")
    exit(1)
}
