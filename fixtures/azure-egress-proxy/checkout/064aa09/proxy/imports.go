// The packages the proxy's own sources import at 064aa09, so that `go mod tidy` keeps the
// same requirements without the sources themselves.
package main

import (
	_ "github.com/Azure/azure-sdk-for-go/sdk/azcore"
	_ "github.com/Azure/azure-sdk-for-go/sdk/azidentity"
	_ "github.com/Azure/azure-sdk-for-go/sdk/storage/azblob"
	_ "github.com/Azure/azure-sdk-for-go/sdk/storage/azblob/blob"
	_ "github.com/MicahParks/keyfunc/v3"
	_ "github.com/golang-jwt/jwt/v5"
	_ "github.com/sirupsen/logrus"
	_ "github.com/stripe/smokescreen/cmd"
	_ "github.com/stripe/smokescreen/pkg/smokescreen"
)

func main() {}
