const replicaSetName = "rs0";
const memberHost = "mongodb:27017";

const admin = db.getSiblingDB("admin");

try {
    const status = admin.runCommand({
        replSetGetStatus: 1
    });

    if (status.ok !== 1) {
        throw status;
    }

    if (status.set !== replicaSetName) {
        throw new Error(`Unexpected replica set: ${status.set}`);
    }

    print("Replica set already initialized.");
} catch (error) {
    if (error.code !== 94) {
        throw error;
    }

    print("Initializing MongoDB replica set...");

    const result = rs.initiate({
        _id: replicaSetName,
        members: [
            {
                _id: 0,
                host: memberHost
            }
        ]
    });

    if (result.ok !== 1) {
        throw new Error(JSON.stringify(result));
    }
}

const maxAttempts = 60;

for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    const hello = admin.runCommand({ hello: 1 });

    if (
        hello.isWritablePrimary &&
        hello.setName === replicaSetName
    ) {
        print("MongoDB replica set is ready.");
        quit(0);
    }

    sleep(1000);
}

throw new Error("MongoDB primary election timed out.");