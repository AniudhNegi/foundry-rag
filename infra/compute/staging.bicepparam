using './main.bicep'

param environment = 'staging'
param deployApproved = false
param location = ''
param namePrefix = 'offline-staging'
param registryName = 'offlineregistry'
param storageName = 'offlinestorage'
param vaultName = 'offlinevault'
param registrySku = ''
param storageSku = ''
param vaultSku = ''
param functionPlanSku = {}
param functionRuntime = {}
param functionScale = {}
param network = {}
param workloads = []
param job = {}
